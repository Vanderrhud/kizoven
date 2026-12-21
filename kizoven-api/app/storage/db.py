"""Pure PostgreSQL persistence layer with connection pooling, `job_clips` fast history, and `FOR UPDATE SKIP LOCKED` queue."""

from __future__ import annotations

import asyncio
import base64
import json
import queue
import threading
import uuid
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator
from weakref import WeakValueDictionary

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.billing.store import BillingStore, Charge, Connection
from app.config import DEFAULT_POSTGRES_URL
from app.contracts.schemas import (
    BLOCK_ORDER,
    BlockRunStatus,
    ClipOverrides,
    JobConfig,
    OutputResolution,
    SourceType,
)
from app.contracts.workspace import validate_job_id


@dataclass(frozen=True)
class MediaCleanupClaim:
    job_id: str
    location: str
    token: str
    attempts: int
    put_expires_at: datetime | None


class JobRecordNotFoundError(KeyError):
    """The job row no longer exists."""


class UploadSessionNotFoundError(KeyError):
    """The upload session does not belong to the job."""


class ClipRecordNotFoundError(KeyError):
    """The clip has no persisted row."""


class JobActiveError(RuntimeError):
    """The job has active work and cannot be deleted."""


class JobStateConflictError(RuntimeError):
    """The job status prevents the requested operation."""


class RevisionConflictError(RuntimeError):
    """The clip was modified by another request (`expected_head_revision_id` mismatch)."""


class JobLeaseLostError(RuntimeError):
    """The worker no longer holds the active PostgreSQL lease for this job."""


class InvalidPaginationCursorError(ValueError):
    """The cursor is malformed or belongs to a different listing."""


_PAGINATION_CURSOR_FIELDS = {
    "jobs": ("created_at", "job_id"),
    "clips": ("created_at", "job_id", "clip_id"),
    "job_clips": ("job_id", "clip_id"),
}


def _validate_pagination_cursor(
    payload: Any, expected_kind: str, job_id: str | None
) -> None:
    if (
        not isinstance(payload, dict)
        or type(payload.get("v")) is not int
        or payload["v"] != 1
        or expected_kind not in _PAGINATION_CURSOR_FIELDS
        or payload.get("kind") != expected_kind
    ):
        raise InvalidPaginationCursorError("Invalid pagination cursor.")

    for field in _PAGINATION_CURSOR_FIELDS[expected_kind]:
        value = payload.get(field)
        if not isinstance(value, str) or not value or "\x00" in value:
            raise InvalidPaginationCursorError("Invalid pagination cursor.")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise InvalidPaginationCursorError("Invalid pagination cursor.") from exc

    if expected_kind == "job_clips" and payload["job_id"] != job_id:
        raise InvalidPaginationCursorError("Invalid pagination cursor.")


def encode_pagination_cursor(
    kind: str, *, job_id: str, created_at: str | None = None, clip_id: str | None = None
) -> str:
    """Encode the sort keys of the last item on a page."""
    fields = {"created_at": created_at, "job_id": job_id, "clip_id": clip_id}
    payload = {"v": 1, "kind": kind}
    payload.update({field: fields[field] for field in _PAGINATION_CURSOR_FIELDS.get(kind, ())})
    _validate_pagination_cursor(payload, kind, job_id)
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_pagination_cursor(
    cursor: str, *, expected_kind: str, job_id: str | None = None
) -> dict[str, Any]:
    """Decode and validate a cursor before using its keys in a query."""
    if not isinstance(cursor, str) or not cursor:
        raise InvalidPaginationCursorError("Invalid pagination cursor.")
    try:
        raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != cursor:
            raise ValueError("Non-canonical cursor encoding.")
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise InvalidPaginationCursorError("Invalid pagination cursor.") from exc
    _validate_pagination_cursor(payload, expected_kind, job_id)
    return payload


def _parse_uuid_str(value: str | uuid.UUID | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return str(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return str(uuid.UUID(text))
    except ValueError:
        return None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _utc_after_hours(hours: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=max(1, int(hours)))).isoformat()


def _parse_job_config(
    raw: Any, min_sec: float = 30.0, max_sec: float = 75.0
) -> dict[str, Any]:
    if isinstance(raw, JobConfig):
        return raw.model_dump()
    if isinstance(raw, dict):
        data = dict(raw)
    elif isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            data = dict(parsed) if isinstance(parsed, dict) else {}
        except Exception:
            data = {}
    else:
        data = {}
    if "explicit_clip_range" in data:
        data["explicit_clip_range"] = bool(data["explicit_clip_range"])
    else:
        data["explicit_clip_range"] = bool("min_clips" in data or "max_clips" in data)
    data.setdefault("min_clip_sec", float(min_sec))
    data.setdefault("max_clip_sec", float(max_sec))
    cfg = JobConfig.model_validate(data)
    return cfg.model_dump()


def _parse_json_obj(raw: Any, default: Any) -> Any:
    if isinstance(raw, type(default)):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, type(default)):
                return parsed
        except Exception:
            pass
    return default


JOB_EVENTS_CHANNEL = "kizoven_job_events"
JOB_QUEUE_CHANNEL = "kizoven_job_queue"


class PostgresNotificationHub:
    """Share one dedicated LISTEN connection among active waiters for this database."""

    _hubs: WeakValueDictionary[str, PostgresNotificationHub] = WeakValueDictionary()
    _hubs_lock = threading.Lock()

    @classmethod
    def for_database(cls, dsn: str) -> PostgresNotificationHub:
        with cls._hubs_lock:
            hub = cls._hubs.get(dsn)
            if hub is None:
                hub = cls(dsn)
                cls._hubs[dsn] = hub
            return hub

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._condition = threading.Condition()
        self._waiters: dict[asyncio.Event, tuple[asyncio.AbstractEventLoop, str, str | None]] = {}
        self._thread: threading.Thread | None = None

    @contextmanager
    def watch(self, channel: str, job_id: str | None = None) -> Iterator[asyncio.Event]:
        wake = asyncio.Event()
        with self._condition:
            self._waiters[wake] = (asyncio.get_running_loop(), channel, job_id)
            if self._thread is None:
                self._thread = threading.Thread(target=self._listen, daemon=True)
                self._thread.start()
        try:
            yield wake
        finally:
            with self._condition:
                self._waiters.pop(wake)
                self._condition.notify_all()

    def _wake(self, channel: str | None = None, job_id: str | None = None) -> None:
        with self._condition:
            for wake, (loop, watched_channel, watched_job) in self._waiters.items():
                if channel is not None and (
                    watched_channel != channel or (watched_job is not None and watched_job != job_id)
                ):
                    continue
                try:
                    loop.call_soon_threadsafe(wake.set)
                except RuntimeError:
                    # The request's event loop may have closed during shutdown.
                    pass

    def _listen(self) -> None:
        while True:
            with self._condition:
                if not self._waiters:
                    self._thread = None
                    return
            try:
                with psycopg.connect(self._dsn, autocommit=True, connect_timeout=3) as conn:
                    conn.execute("LISTEN kizoven_job_events")
                    conn.execute("LISTEN kizoven_job_queue")
                    # Recheck committed data after connecting or reconnecting.
                    self._wake()
                    while True:
                        with self._condition:
                            if not self._waiters:
                                break
                        for notice in conn.notifies(timeout=0.5):
                            job_id = notice.payload
                            if notice.channel == JOB_EVENTS_CHANNEL:
                                job_id = job_id.rpartition(":")[0]
                            self._wake(notice.channel, job_id)
            except psycopg.Error:
                # Consumers poll independently while LISTEN is unavailable.
                with self._condition:
                    if self._waiters:
                        self._condition.wait(timeout=0.5)


class _PostgresConnectionPool:
    """Thread-safe PostgreSQL connection pool bounded by `[min_size, max_size]`."""

    def __init__(self, dsn: str, *, min_size: int = 1, max_size: int = 10) -> None:
        self.dsn = dsn
        self.min_size = max(1, int(min_size))
        self.max_size = max(self.min_size, int(max_size))
        self._idle: queue.LifoQueue[psycopg.Connection[dict[str, Any]]] = queue.LifoQueue()
        self._slots = threading.BoundedSemaphore(self.max_size)
        self._closed = False
        self._lock = threading.Lock()
        self._native_pool: Any | None = None

        try:
            from psycopg_pool import ConnectionPool  # type: ignore

            self._native_pool = ConnectionPool(
                conninfo=self.dsn,
                min_size=self.min_size,
                max_size=self.max_size,
                kwargs={"row_factory": dict_row},
            )
        except ImportError:
            self._native_pool = None

    def _open_conn(self) -> psycopg.Connection[dict[str, Any]]:
        return psycopg.connect(self.dsn, row_factory=dict_row)

    @staticmethod
    def _is_usable(conn: psycopg.Connection[dict[str, Any]]) -> bool:
        return not (getattr(conn, "closed", False) or getattr(conn, "broken", False))

    @contextmanager
    def connection(self) -> Iterator[psycopg.Connection[dict[str, Any]]]:
        if self._native_pool is not None:
            with self._native_pool.connection() as conn:
                try:
                    yield conn
                    if self._is_usable(conn):
                        conn.commit()
                except BaseException:
                    if self._is_usable(conn):
                        try:
                            conn.rollback()
                        except Exception:
                            pass
                    raise
            return

        self._slots.acquire()
        conn: psycopg.Connection[dict[str, Any]] | None = None
        discard = False
        try:
            while not self._idle.empty():
                candidate = self._idle.get_nowait()
                if self._is_usable(candidate):
                    conn = candidate
                    break
                try:
                    candidate.close()
                except Exception:
                    pass

            if conn is None:
                conn = self._open_conn()

            try:
                yield conn
                if self._is_usable(conn):
                    conn.commit()
            except BaseException:
                if self._is_usable(conn):
                    try:
                        conn.rollback()
                    except Exception:
                        discard = True
                else:
                    discard = True
                raise
        except BaseException:
            if conn is not None and (discard or self._closed or not self._is_usable(conn)):
                try:
                    conn.close()
                except Exception:
                    pass
                conn = None
            raise
        finally:
            if conn is not None:
                if not discard and not self._closed and self._is_usable(conn):
                    self._idle.put(conn)
                else:
                    try:
                        conn.close()
                    except Exception:
                        pass
            self._slots.release()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._native_pool is not None:
                self._native_pool.close()
                return
            while not self._idle.empty():
                try:
                    conn = self._idle.get_nowait()
                    conn.close()
                except Exception:
                    pass


class JobRepository:
    """Pure PostgreSQL repository for Auto-Clipper jobs, block states, clip summaries, and transactional queue."""

    # Acquire parent job locks before child locks, and clip locks before queue locks.
    backend_name = "postgres"

    def __init__(
        self,
        database_url: str = DEFAULT_POSTGRES_URL,
        *,
        pool_min: int = 1,
        pool_max: int = 10,
        default_lease_ttl_sec: int = 120,
    ) -> None:
        resolved = str(database_url or "").strip() or DEFAULT_POSTGRES_URL
        if not resolved.startswith(("postgresql://", "postgres://")):
            raise ValueError(
                f"JobRepository requires a PostgreSQL connection URL (got '{resolved}')"
            )
        self.database_url = resolved
        self.pool_min = max(1, int(pool_min))
        self.pool_max = max(self.pool_min, int(pool_max))
        self.default_lease_ttl_sec = max(1, int(default_lease_ttl_sec))
        self._pool = _PostgresConnectionPool(
            self.database_url, min_size=self.pool_min, max_size=self.pool_max
        )
        self.billing: BillingStore | None = None
        self.notifications = PostgresNotificationHub.for_database(self.database_url)
        self.init_db()

    def close(self) -> None:
        """Close all pooled PostgreSQL connections."""
        self._pool.close()

    @contextmanager
    def _connect(self) -> Iterator[psycopg.Connection[dict[str, Any]]]:
        with self._pool.connection() as conn:
            yield conn

    def init_db(self) -> None:
        """Create and upgrade the job persistence schema."""
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    user_id TEXT,
                    source_type TEXT NOT NULL,
                    source_uri TEXT NOT NULL,
                    title TEXT,
                    min_clip_sec DOUBLE PRECISION NOT NULL DEFAULT 30.0,
                    max_clip_sec DOUBLE PRECISION NOT NULL DEFAULT 75.0,
                    job_config JSONB NOT NULL DEFAULT '{}'::jsonb,
                    telemetry JSONB NOT NULL DEFAULT '{}'::jsonb,
                    status TEXT NOT NULL,
                    expires_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS telemetry JSONB NOT NULL DEFAULT '{}'::jsonb;"
            )
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS expires_at TEXT;"
            )
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS lease_token UUID;"
            )
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ;"
            )
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS source_duration_sec DOUBLE PRECISION;"
            )
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS upload_fingerprint TEXT;"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS upload_sessions (
                    upload_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    backend TEXT NOT NULL,
                    staging_key TEXT NOT NULL,
                    target_source_uri TEXT NOT NULL,
                    r2_multipart_upload_id TEXT,
                    expected_size_bytes BIGINT NOT NULL,
                    expected_sha256 TEXT,
                    chunk_size_bytes INTEGER NOT NULL,
                    total_parts INTEGER NOT NULL,
                    uploaded_parts JSONB NOT NULL DEFAULT '{}'::jsonb,
                    status TEXT NOT NULL,
                    verified_size_bytes BIGINT,
                    verified_sha256 TEXT,
                    sealed_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    size_overflow JSONB NOT NULL DEFAULT '{}'::jsonb
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_upload_sessions_job_status ON upload_sessions (job_id, status)"
            )
            conn.execute(
                """
                DO $$
                BEGIN
                    ALTER TABLE jobs
                        ADD CONSTRAINT jobs_lease_pair CHECK (
                            (lease_token IS NULL) = (lease_expires_at IS NULL)
                        );
                EXCEPTION
                    WHEN duplicate_object THEN NULL;
                END $$;
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS jobs_lease_expiry_idx
                    ON jobs (lease_expires_at)
                    WHERE lease_token IS NOT NULL;
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_blocks (
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    block_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    adapter_name TEXT,
                    mode TEXT,
                    output_artifact TEXT,
                    duration_ms INTEGER,
                    error_message TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (job_id, block_name)
                );
                """
            )
            conn.execute(
                "ALTER TABLE job_blocks ADD COLUMN IF NOT EXISTS duration_ms INTEGER;"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_events (
                    event_id BIGSERIAL PRIMARY KEY,
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    event_type TEXT NOT NULL DEFAULT 'job_update',
                    payload JSONB NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_job_events_job_id_event_id ON job_events (job_id, event_id)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_queue (
                    queue_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    action TEXT NOT NULL DEFAULT 'run_all',
                    status TEXT NOT NULL DEFAULT 'queued',
                    worker_id TEXT,
                    error_message TEXT,
                    heartbeat_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_clips (
                    clip_id TEXT NOT NULL,
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    user_id TEXT,
                    title TEXT NOT NULL,
                    hook TEXT NOT NULL,
                    virality_score INTEGER NOT NULL DEFAULT 0,
                    duration_sec DOUBLE PRECISION NOT NULL DEFAULT 0.0,
                    video_key TEXT NOT NULL,
                    subtitle_key TEXT NOT NULL,
                    poster_key TEXT,
                    social_caption TEXT,
                    hashtags JSONB NOT NULL DEFAULT '[]'::jsonb,
                    file_size_bytes BIGINT NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (job_id, clip_id)
                );
                """
            )
            conn.execute(
                "ALTER TABLE job_clips ADD COLUMN IF NOT EXISTS reason TEXT;"
            )
            conn.execute(
                "ALTER TABLE job_clips ADD COLUMN IF NOT EXISTS is_heatmap_peak BOOLEAN NOT NULL DEFAULT FALSE;"
            )
            conn.execute(
                "ALTER TABLE job_clips ADD COLUMN IF NOT EXISTS overrides JSONB NOT NULL DEFAULT '{}'::jsonb;"
            )
            conn.execute(
                "ALTER TABLE job_clips ADD COLUMN IF NOT EXISTS render_status TEXT NOT NULL DEFAULT 'ready';"
            )
            conn.execute(
                "ALTER TABLE job_clips ADD COLUMN IF NOT EXISTS render_error TEXT;"
            )
            conn.execute(
                "ALTER TABLE job_clips ADD COLUMN IF NOT EXISTS updated_at TEXT;"
            )
            conn.execute(
                "ALTER TABLE job_clips ADD COLUMN IF NOT EXISTS poster_key TEXT;"
            )
            conn.execute(
                "ALTER TABLE job_clips ADD COLUMN IF NOT EXISTS revision_id TEXT NOT NULL DEFAULT '';"
            )
            conn.execute(
                """
                UPDATE job_clips
                SET revision_id = replace(gen_random_uuid()::text, '-', '')
                WHERE revision_id = '';
                """
            )
            conn.execute(
                """
                ALTER TABLE jobs ADD COLUMN IF NOT EXISTS analysis_status TEXT NOT NULL DEFAULT 'pending',
                    ADD COLUMN IF NOT EXISTS source_version INTEGER NOT NULL DEFAULT 1;
                ALTER TABLE job_clips ADD COLUMN IF NOT EXISTS exported_revision_id TEXT;
                ALTER TABLE job_queue ADD COLUMN IF NOT EXISTS lease_token UUID,
                    ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ,
                    ADD COLUMN IF NOT EXISTS clip_id TEXT,
                    ADD COLUMN IF NOT EXISTS export_id TEXT;
                DO $$
                BEGIN
                    ALTER TABLE job_queue ADD CONSTRAINT job_queue_lease_pair
                        CHECK ((lease_token IS NULL) = (lease_expires_at IS NULL));
                    ALTER TABLE job_queue ADD CONSTRAINT job_queue_export_pair
                        CHECK ((clip_id IS NULL) = (export_id IS NULL));
                EXCEPTION WHEN duplicate_object THEN NULL;
                END $$;
                CREATE INDEX IF NOT EXISTS job_queue_lease_expiry_idx ON job_queue (lease_expires_at)
                    WHERE status = 'claimed' AND clip_id IS NOT NULL;
                CREATE INDEX IF NOT EXISTS job_queue_active_clip_idx ON job_queue (job_id, clip_id)
                    WHERE status IN ('queued', 'claimed');
                CREATE TABLE IF NOT EXISTS clip_revisions (
                    revision_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    clip_id TEXT NOT NULL,
                    overrides JSONB NOT NULL DEFAULT '{}'::jsonb,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS clip_revisions_history_idx
                    ON clip_revisions (job_id, clip_id, created_at DESC);
                CREATE TABLE IF NOT EXISTS clip_exports (
                    export_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    clip_id TEXT NOT NULL,
                    revision_id TEXT NOT NULL REFERENCES clip_revisions(revision_id),
                    queue_id TEXT REFERENCES job_queue(queue_id) ON DELETE SET NULL,
                    status TEXT NOT NULL,
                    output_resolution TEXT NOT NULL,
                    start_block TEXT NOT NULL,
                    billing_key TEXT,
                    credits_charged INTEGER NOT NULL DEFAULT 0,
                    video_key TEXT,
                    subtitle_key TEXT,
                    poster_key TEXT,
                    file_size_bytes BIGINT,
                    duration_sec DOUBLE PRECISION,
                    error_message TEXT,
                    error_code TEXT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    started_at TIMESTAMPTZ,
                    completed_at TIMESTAMPTZ,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS clip_exports_history_idx
                    ON clip_exports (job_id, clip_id, created_at DESC);
                UPDATE jobs j SET analysis_status = 'completed'
                WHERE j.analysis_status = 'pending' AND EXISTS (
                    SELECT 1 FROM job_blocks b
                    WHERE b.job_id = j.job_id AND b.block_name = 'curator' AND b.status = 'completed'
                );
                """
            )
            # PostgreSQL indexes for history listings and queue polling
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_user_created ON jobs (user_id, created_at DESC);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_status_created ON jobs (status, created_at DESC);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_job_queue_status_created ON job_queue (status, created_at ASC);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_job_clips_job_id ON job_clips (job_id);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_job_clips_user_created ON job_clips (user_id, created_at DESC);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_user_created_id "
                "ON jobs (user_id, created_at DESC, job_id DESC);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_job_clips_user_created_id "
                "ON job_clips (user_id, created_at DESC, job_id DESC, clip_id DESC);"
            )

            conn.execute(
                "ALTER TABLE job_queue ADD COLUMN IF NOT EXISTS render_resolution TEXT"
            )
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS billing_pending JSONB NOT NULL DEFAULT '{}'::jsonb"
            )

            conn.execute("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS r2_put_expires_at TIMESTAMPTZ")
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS r2_legacy_put_targets JSONB"
            )
            conn.execute(
                """
                UPDATE jobs SET r2_legacy_put_targets = '[null]'::jsonb
                WHERE r2_legacy_put_targets IS NULL AND r2_put_expires_at IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM upload_sessions WHERE upload_sessions.job_id = jobs.job_id)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS media_cleanup_rollout (
                    singleton BOOLEAN PRIMARY KEY CHECK (singleton),
                    started_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
                )
                """
            )
            conn.execute("INSERT INTO media_cleanup_rollout (singleton) VALUES (TRUE) ON CONFLICT DO NOTHING")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_erasure_guards (
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    guard_id TEXT NOT NULL,
                    writer TEXT NOT NULL,
                    requested_lifetime_sec INTEGER,
                    provider_deadline TIMESTAMPTZ,
                    publication_pending BOOLEAN NOT NULL DEFAULT FALSE,
                    PRIMARY KEY (job_id, guard_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_media_cleanup (
                    job_id TEXT NOT NULL,
                    location TEXT NOT NULL,
                    put_expires_at TIMESTAMPTZ,
                    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    claim_token TEXT,
                    claim_until TIMESTAMPTZ,
                    error_category TEXT,
                    PRIMARY KEY (job_id, location)
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_job_media_cleanup_due ON job_media_cleanup (next_attempt_at)")

    @contextmanager
    def locked_job(
        self, job_id: str, *, user_id: str | None = None
    ) -> Iterator[tuple[Connection, dict[str, Any]]]:
        with self._connect() as conn:
            yield conn, self._lock_job(conn, job_id, user_id=user_id)

    @staticmethod
    def record_put_grant(
        conn: Connection, job_id: str, expires_sec: int, *, legacy_target: str | None = None
    ) -> None:
        conn.execute(
            """
            UPDATE jobs SET
                r2_put_expires_at = GREATEST(r2_put_expires_at, put_grant.expires_at),
                r2_legacy_put_targets = CASE
                    WHEN %(target)s::text IS NULL OR r2_legacy_put_targets ? %(target)s::text
                        THEN r2_legacy_put_targets
                    ELSE COALESCE(r2_legacy_put_targets, '[]'::jsonb)
                        || jsonb_build_array(%(target)s::text) END
            FROM (SELECT clock_timestamp() + %(seconds)s * INTERVAL '1 second' AS expires_at) put_grant
            WHERE job_id = %(job)s
            """,
            {"target": legacy_target, "seconds": expires_sec, "job": job_id},
        )

    @staticmethod
    def try_lock_out_legacy_upload(conn: Connection, job_id: str) -> bool:
        row = conn.execute(
            "SELECT pg_try_advisory_xact_lock(hashtextextended('legacy-upload:' || %s::text, 0)) AS acquired",
            (job_id,),
        ).fetchone()
        return bool(row and row["acquired"])

    @contextmanager
    def legacy_local_upload(self, job_id: str, *, user_id: str) -> Iterator[tuple[Connection, dict[str, Any]]]:
        """Keep legacy filesystem writes fenced across API processes without holding the job row."""
        with self._connect() as conn:
            conn.execute(
                "SELECT pg_advisory_xact_lock_shared(hashtextextended('legacy-upload:' || %s::text, 0))",
                (job_id,),
            )
            job = conn.execute(
                "SELECT * FROM jobs WHERE job_id = %s AND user_id = %s", (job_id, user_id)
            ).fetchone()
            if job is None:
                raise JobRecordNotFoundError(f"Job not found: {job_id}")
            yield conn, job

    @staticmethod
    def _upload_receipt(row: dict[str, Any]) -> dict[str, Any]:
        row = dict(row)
        row.update(row.pop("size_overflow"))
        parts = row["uploaded_parts"]
        return {
            **row,
            "missing_parts": [
                number for number in range(1, row["total_parts"] + 1) if str(number) not in parts
            ],
        }

    def create_upload_session(
        self, *, job_id: str, upload_id: str, user_id: str, filename: str, backend: str,
        staging_key: str, target_source_uri: str, expected_size_bytes: int,
        chunk_size_bytes: int, total_parts: int, expected_sha256: str | None = None,
        r2_multipart_upload_id: str | None = None, conn: Connection | None = None,
    ) -> dict[str, Any]:
        """Create one active session under the parent lock, which callers may already hold."""
        scope = self.locked_job(job_id, user_id=user_id) if conn is None else nullcontext((conn, None))
        with scope as (tx, _job):
            if self.has_unsealed_upload_session(job_id, tx) or self.has_sealed_upload_session(job_id, tx):
                raise JobStateConflictError("Job already has an active or sealed upload session")
            if backend == "local" and not self.try_lock_out_legacy_upload(tx, job_id):
                raise JobStateConflictError("A legacy local upload is in progress")
            now = _utc_now()
            # Keep the session columns' native integer types and retain larger client values exactly.
            overflow = {}
            if chunk_size_bytes > 2**31 - 1:
                overflow["chunk_size_bytes"], chunk_size_bytes = chunk_size_bytes, 2**31 - 1
            if expected_size_bytes > 2**63 - 1:
                overflow["expected_size_bytes"], expected_size_bytes = expected_size_bytes, 2**63 - 1
            row = tx.execute(
                """
                INSERT INTO upload_sessions (
                    job_id, upload_id, user_id, filename, backend, staging_key, target_source_uri,
                    r2_multipart_upload_id, expected_size_bytes, expected_sha256, chunk_size_bytes,
                    total_parts, status, created_at, updated_at, size_overflow
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'uploading', %s, %s, %s)
                RETURNING *
                """,
                (job_id, upload_id, user_id, filename, backend, staging_key, target_source_uri,
                 r2_multipart_upload_id, expected_size_bytes, expected_sha256, chunk_size_bytes,
                 total_parts, now, now, Jsonb(overflow)),
            ).fetchone()
            assert row is not None
            return self._upload_receipt(row)

    def get_upload_session(
        self, job_id: str, upload_id: str, *, user_id: str | None = None,
        conn: Connection | None = None,
    ) -> dict[str, Any] | None:
        with (self._connect() if conn is None else nullcontext(conn)) as tx:
            row = tx.execute(
                """
                SELECT * FROM upload_sessions WHERE job_id = %s AND upload_id = %s
                    AND (%s::text IS NULL OR user_id = %s)
                """,
                (job_id, upload_id, user_id, user_id),
            ).fetchone()
            return self._upload_receipt(row) if row is not None else None

    def record_upload_part(
        self, conn: Connection, job_id: str, upload_id: str, *,
        part_number: int, size_bytes: int, etag: str, sha256: str | None = None,
    ) -> dict[str, Any]:
        return self.record_upload_parts(conn, job_id, upload_id, {
            str(part_number): {"size_bytes": size_bytes, "etag": etag, "sha256": sha256}
        })

    def record_upload_parts(
        self, conn: Connection, job_id: str, upload_id: str, parts: dict[str, dict[str, Any]]
    ) -> dict[str, Any]:
        row = conn.execute(
            """
            UPDATE upload_sessions SET uploaded_parts = uploaded_parts || %(parts)s,
                updated_at = CASE WHEN uploaded_parts @> %(parts)s THEN updated_at ELSE %(now)s END
            WHERE job_id = %(job)s AND upload_id = %(id)s AND status = 'uploading' RETURNING *
            """,
            {"parts": Jsonb(parts), "now": _utc_now(), "job": job_id, "id": upload_id},
        ).fetchone()
        if row is None:
            raise JobStateConflictError("Upload session is not uploading")
        return self._upload_receipt(row)

    def seal_upload_session(
        self, conn: Connection, job_id: str, upload_id: str, *,
        verified_size_bytes: int, verified_sha256: str | None = None,
    ) -> dict[str, Any]:
        now = _utc_now()
        overflow = {}
        if verified_size_bytes > 2**63 - 1:
            overflow["verified_size_bytes"], verified_size_bytes = verified_size_bytes, 2**63 - 1
        session = conn.execute(
            """
            UPDATE upload_sessions SET status = 'sealed', sealed_at = %(now)s, updated_at = %(now)s,
                verified_size_bytes = %(size)s, verified_sha256 = %(sha)s,
                size_overflow = size_overflow || %(overflow)s
            WHERE job_id = %(job)s AND upload_id = %(id)s AND status = 'uploading' RETURNING *
            """,
            {"now": now, "size": verified_size_bytes, "sha": verified_sha256,
             "overflow": Jsonb(overflow), "job": job_id, "id": upload_id},
        ).fetchone()
        if session is None:
            raise JobStateConflictError("Upload session is not uploading")
        conn.execute(
            """
            UPDATE jobs SET source_uri = %(uri)s, updated_at = %(now)s,
                upload_fingerprint = CASE WHEN %(sha)s::text IS NOT NULL THEN
                    COALESCE(NULLIF(upload_fingerprint, ''), %(sha)s) ELSE upload_fingerprint END
            WHERE job_id = %(job)s
            """,
            {"uri": session["target_source_uri"], "now": now, "sha": verified_sha256, "job": job_id},
        )
        return self._upload_receipt(session)

    def abort_upload_session(self, conn: Connection, job_id: str, upload_id: str) -> dict[str, Any]:
        row = conn.execute(
            """
            UPDATE upload_sessions SET status = 'aborted', updated_at = %s
            WHERE job_id = %s AND upload_id = %s AND status = 'uploading' RETURNING *
            """,
            (_utc_now(), job_id, upload_id),
        ).fetchone()
        if row is not None:
            return self._upload_receipt(row)
        session = self.get_upload_session(job_id, upload_id, conn=conn)
        if session is None:
            raise UploadSessionNotFoundError(f"Upload session not found: {upload_id}")
        if session["status"] != "aborted":
            raise JobStateConflictError("Sealed upload sessions cannot be aborted")
        return session

    def has_unsealed_upload_session(self, job_id: str, conn: Connection | None = None) -> bool:
        with (self._connect() if conn is None else nullcontext(conn)) as tx:
            return tx.execute(
                """
                SELECT 1 FROM upload_sessions WHERE job_id = %s AND status = 'uploading'
                  AND NOT EXISTS (
                      SELECT 1 FROM upload_sessions WHERE job_id = %s AND status = 'sealed'
                  )
                LIMIT 1
                """,
                (job_id, job_id),
            ).fetchone() is not None

    def has_sealed_upload_session(self, job_id: str, conn: Connection | None = None) -> bool:
        with (self._connect() if conn is None else nullcontext(conn)) as tx:
            return tx.execute(
                "SELECT 1 FROM upload_sessions WHERE job_id = %s AND status = 'sealed' LIMIT 1",
                (job_id,),
            ).fetchone() is not None

    def list_active_upload_sessions(
        self, job_id: str, conn: Connection | None = None
    ) -> list[dict[str, Any]]:
        with (self._connect() if conn is None else nullcontext(conn)) as tx:
            rows = tx.execute(
                "SELECT * FROM upload_sessions WHERE job_id = %s AND status = 'uploading'", (job_id,)
            ).fetchall()
            return [self._upload_receipt(row) for row in rows]

    def require_upload_ready(self, job: dict[str, Any], conn: Connection | None = None) -> None:
        if job["source_type"] == "uploaded_media" and self.has_unsealed_upload_session(job["job_id"], conn):
            raise JobStateConflictError("Upload session must be completed or aborted before processing can start")

    def set_erasure_guard(
        self, job_id: str, guard_id: str, writer: str, *, lifetime_sec: int | None = None
    ) -> None:
        with self.locked_job(job_id) as (conn, _job):
            conn.execute(
                """
                INSERT INTO job_erasure_guards (job_id, guard_id, writer, requested_lifetime_sec)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (job_id, guard_id) DO UPDATE SET
                    requested_lifetime_sec = EXCLUDED.requested_lifetime_sec, provider_deadline = NULL
                """,
                (job_id, guard_id, writer, lifetime_sec),
            )

    def confirm_writer_timeout(self, job_id: str, guard_id: str) -> None:
        """Record a conservative deadline only once the provider has acknowledged the timeout."""
        with self.locked_job(job_id) as (conn, _job):
            conn.execute(
                """
                UPDATE job_erasure_guards SET
                    provider_deadline = clock_timestamp() + requested_lifetime_sec * INTERVAL '1 second'
                WHERE job_id = %s AND guard_id = %s
                """,
                (job_id, guard_id),
            )

    def set_writer_publication_pending(self, job_id: str, guard_id: str, pending: bool) -> None:
        with self.locked_job(job_id) as (conn, _job):
            conn.execute(
                "UPDATE job_erasure_guards SET publication_pending = %s WHERE job_id = %s AND guard_id = %s",
                (pending, job_id, guard_id),
            )

    def clear_erasure_guard(self, job_id: str, guard_id: str) -> None:
        with self.locked_job(job_id) as (conn, _job):
            conn.execute(
                "DELETE FROM job_erasure_guards WHERE job_id = %s AND guard_id = %s",
                (job_id, guard_id),
            )

    @staticmethod
    def queue_claim_is_current(conn: Connection, item: dict[str, Any]) -> bool:
        return conn.execute(
            """
            SELECT 1 FROM job_queue WHERE job_id = %s AND queue_id = %s AND status = 'claimed'
                AND worker_id = %s AND (
                    (lease_token = %s::uuid AND lease_expires_at > clock_timestamp())
                    OR (lease_token IS NULL AND %s::uuid IS NULL AND heartbeat_at = %s)
                )
            """,
            (item["job_id"], item["queue_id"], item["worker_id"],
             item.get("lease_token"), item.get("lease_token"), item["heartbeat_at"]),
        ).fetchone() is not None

    @staticmethod
    def _assert_job_inactive(
        conn: Connection, job: dict[str, Any], is_live: Callable[[str], bool]
    ) -> None:
        job_id = job["job_id"]
        if (
            is_live(job_id)
            or job["status"] in ("queued", "running")
            or conn.execute(
                """
                SELECT 1 FROM jobs WHERE job_id = %(id)s
                    AND lease_token IS NOT NULL AND lease_expires_at > clock_timestamp()
                UNION ALL SELECT 1 FROM job_queue WHERE job_id = %(id)s AND status IN ('queued', 'claimed')
                UNION ALL SELECT 1 FROM job_blocks WHERE job_id = %(id)s AND status = 'running'
                UNION ALL SELECT 1 FROM job_clips WHERE job_id = %(id)s AND render_status = 'rendering'
                UNION ALL SELECT 1 FROM job_erasure_guards WHERE job_id = %(id)s
                    AND (publication_pending OR provider_deadline IS NULL OR provider_deadline > clock_timestamp())
                LIMIT 1
                """,
                {"id": job_id},
            ).fetchone() is not None
            or not JobRepository.try_lock_out_legacy_upload(conn, job_id)
        ):
            raise JobActiveError("Cannot delete an active (queued or running) job; cancel it first.")

    @staticmethod
    def _enqueue_media_cleanup(
        conn: Connection, job: dict[str, Any], location: str, *, r2: bool
    ) -> None:
        job_id = validate_job_id(job["job_id"])
        conn.execute(
            """
            INSERT INTO job_media_cleanup (job_id, location, put_expires_at)
            SELECT %(id)s, %(location)s, CASE WHEN %(r2)s THEN GREATEST(
                %(deadline)s::timestamptz,
                CASE WHEN %(uploaded)s AND %(created)s::timestamptz <= started_at
                    THEN started_at + INTERVAL '24 hours' END
            ) END
            FROM media_cleanup_rollout WHERE singleton
            ON CONFLICT (job_id, location) DO NOTHING
            """,
            {
                "id": job_id, "location": location, "r2": r2,
                "deadline": job["r2_put_expires_at"], "created": job["created_at"],
                "uploaded": job["source_type"] == "uploaded_media",
            },
        )

    def erase_owned_jobs(
        self, conn: Connection, user_id: str, *, is_live: Callable[[str], bool],
        cleanup_location: str, r2: bool,
    ) -> list[str]:
        jobs = conn.execute(
            "SELECT * FROM jobs WHERE user_id = %s ORDER BY job_id FOR UPDATE", (user_id,)
        ).fetchall()
        for job in jobs:
            self._assert_job_inactive(conn, job, is_live)
        for job in jobs:
            self._enqueue_media_cleanup(conn, job, cleanup_location, r2=r2)
        conn.execute("DELETE FROM jobs WHERE user_id = %s", (user_id,))
        return [job["job_id"] for job in jobs]

    def claim_media_cleanup(
        self, *, job_ids: list[str] | None = None, now: datetime | None = None
    ) -> MediaCleanupClaim | None:
        token = uuid.uuid4().hex
        with self._connect() as conn:
            row = conn.execute(
                """
                WITH ts AS (
                    SELECT COALESCE(%(now)s::timestamptz, clock_timestamp()) AS current_ts
                ),
                candidate AS (
                    SELECT j.job_id, j.location FROM job_media_cleanup AS j, ts
                    WHERE j.next_attempt_at <= ts.current_ts
                      AND (j.claim_until IS NULL OR j.claim_until <= ts.current_ts)
                      AND (%(ids)s::text[] IS NULL OR j.job_id = ANY(%(ids)s))
                    ORDER BY j.next_attempt_at, j.job_id, j.location LIMIT 1
                    FOR UPDATE OF j SKIP LOCKED
                )
                UPDATE job_media_cleanup AS work SET claim_token = %(token)s,
                    claim_until = ts.current_ts + INTERVAL '2 minutes', attempts = work.attempts + 1
                FROM candidate, ts WHERE (work.job_id, work.location) = (candidate.job_id, candidate.location)
                RETURNING work.job_id, work.location, work.attempts, work.put_expires_at
                """,
                {"now": now, "ids": job_ids, "token": token},
            ).fetchone()
            return MediaCleanupClaim(token=token, **row) if row else None

    def finish_media_cleanup(
        self, claim: MediaCleanupClaim, *, retry_at: datetime | None = None,
        error_category: str | None = None,
    ) -> None:
        key = (claim.job_id, claim.location, claim.token)
        with self._connect() as conn:
            if retry_at is None:
                conn.execute(
                    "DELETE FROM job_media_cleanup WHERE job_id = %s AND location = %s AND claim_token = %s",
                    key,
                )
            else:
                conn.execute(
                    """
                    UPDATE job_media_cleanup SET next_attempt_at = %s, error_category = %s,
                        claim_token = NULL, claim_until = NULL
                    WHERE job_id = %s AND location = %s AND claim_token = %s
                    """,
                    (retry_at, error_category, *key),
                )

    def media_cleanup_pending(self, job_ids: list[str]) -> bool:
        with self._connect() as conn:
            return conn.execute(
                "SELECT 1 FROM job_media_cleanup WHERE job_id = ANY(%s) LIMIT 1",
                (job_ids,),
            ).fetchone() is not None

    def unresolved_erasure_guards(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT count(*) AS total FROM job_erasure_guards
                WHERE publication_pending OR provider_deadline IS NULL OR provider_deadline > clock_timestamp()
                """
            ).fetchone()
            assert row is not None
            return row["total"]

    @staticmethod
    def _lock_job(
        conn: Connection, job_id: str, *, user_id: str | None = None
    ) -> dict[str, Any]:
        job = conn.execute(
            "SELECT * FROM jobs WHERE job_id = %s AND (%s::text IS NULL OR user_id = %s) FOR UPDATE",
            (job_id, user_id, user_id),
        ).fetchone()
        if job is None:
            raise JobRecordNotFoundError(f"Job not found: {job_id}")
        return job

    @staticmethod
    def _write_pending(conn: Connection, job: dict[str, Any]) -> None:
        conn.execute(
            "UPDATE jobs SET billing_pending = %s WHERE job_id = %s",
            (Jsonb(job["billing_pending"]), job["job_id"]),
        )

    def has_active_analysis_charge(self, job_id: str, user_id: str | None) -> bool:
        """Return True if an unrefunded analysis charge already exists for `(user_id, job_id)`."""
        if self.billing is None or not user_id:
            return False
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM credit_ledger AS charge
                WHERE charge.user_id = %s AND charge.job_id = %s
                  AND charge.entry_type = 'charge' AND charge.reason = 'analysis'
                  AND NOT EXISTS (
                      SELECT 1 FROM credit_ledger AS refund
                      WHERE refund.user_id = charge.user_id AND refund.entry_type = 'refund'
                        AND refund.idempotency_key = 'refund:' || charge.idempotency_key
                  )
                LIMIT 1
                """,
                (user_id, job_id),
            ).fetchone()
            return row is not None

    @staticmethod
    def _verify_job_lease_in_tx(
        conn: Connection, job_id: str, lease_token: str | None
    ) -> bool:
        clean_token = _parse_uuid_str(lease_token)
        if clean_token is None:
            return False
        row = conn.execute(
            """
            SELECT 1 FROM jobs
            WHERE job_id = %s
              AND lease_token = %s::uuid
              AND lease_expires_at > clock_timestamp()
              AND status <> 'cancelled'
            """,
            (job_id, clean_token),
        ).fetchone()
        return row is not None

    def acquire_job_lease(
        self,
        job_id: str,
        *,
        user_id: str | None = None,
        lease_ttl_sec: int | None = None,
        require_upload_ready: bool = False,
    ) -> str | None:
        """Atomically acquire an execution lease on `job_id` for synchronous runs."""
        ttl = max(1, int(lease_ttl_sec if lease_ttl_sec is not None else self.default_lease_ttl_sec))
        token = str(uuid.uuid4())
        with self._connect() as conn:
            job = conn.execute(
                "SELECT job_id, user_id, status, source_type FROM jobs WHERE job_id = %s FOR UPDATE",
                (job_id,),
            ).fetchone()
            if job is None or (user_id is not None and job["user_id"] != user_id):
                return None
            if require_upload_ready:
                self.require_upload_ready(job, conn)
            row = conn.execute(
                """
                UPDATE jobs AS j
                SET lease_token = %s::uuid,
                    lease_expires_at = clock_timestamp() + make_interval(secs => %s)
                WHERE j.job_id = %s
                  AND (%s::text IS NULL OR j.user_id = %s)
                  AND j.status <> 'cancelled'
                  AND j.lease_token IS NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM job_queue AS q
                      WHERE q.job_id = j.job_id AND q.status IN ('queued', 'claimed')
                  )
                RETURNING j.lease_token
                """,
                (token, ttl, job_id, user_id, user_id),
            ).fetchone()
            return str(row["lease_token"]) if row is not None else None

    def renew_job_lease(
        self,
        job_id: str,
        lease_token: str,
        *,
        lease_ttl_sec: int | None = None,
        queue_id: str | None = None,
    ) -> bool:
        """Extend an active lease's expiry under the parent job lock. Returns False if lease was lost."""
        clean_token = _parse_uuid_str(lease_token)
        if clean_token is None:
            return False
        ttl = max(1, int(lease_ttl_sec if lease_ttl_sec is not None else self.default_lease_ttl_sec))
        now = _utc_now()
        with self._connect() as conn:
            locked = conn.execute(
                "SELECT job_id FROM jobs WHERE job_id = %s FOR UPDATE",
                (job_id,),
            ).fetchone()
            if locked is None or (
                queue_id is not None and not self._verify_queue_lease_in_tx(conn, queue_id, clean_token)
            ):
                return False
            updated = conn.execute(
                """
                UPDATE jobs
                SET lease_expires_at = clock_timestamp() + make_interval(secs => %s)
                WHERE job_id = %s
                  AND lease_token = %s::uuid
                  AND lease_expires_at > clock_timestamp()
                  AND status <> 'cancelled'
                RETURNING lease_expires_at
                """,
                (ttl, job_id, clean_token),
            ).fetchone()
            if updated is None:
                return False
            if queue_id is not None:
                conn.execute(
                    """
                    UPDATE job_queue
                    SET heartbeat_at = %s, updated_at = %s, lease_expires_at = %s
                    WHERE queue_id = %s AND job_id = %s AND status = 'claimed'
                      AND (lease_token = %s::uuid OR lease_token IS NULL)
                    """,
                    (now, now, updated["lease_expires_at"], queue_id, job_id, clean_token),
                )
            return True

    def verify_job_lease(self, job_id: str, lease_token: str) -> bool:
        """Return True iff `lease_token` currently holds an unexpired lease on `job_id`."""
        clean_token = _parse_uuid_str(lease_token)
        if clean_token is None:
            return False
        with self._connect() as conn:
            return self._verify_job_lease_in_tx(conn, job_id, clean_token)

    def release_job_lease(self, job_id: str, lease_token: str) -> bool:
        """Clear `lease_token` and `lease_expires_at` iff `lease_token` matches the current holder."""
        clean_token = _parse_uuid_str(lease_token)
        if clean_token is None:
            return False
        with self._connect() as conn:
            locked = conn.execute(
                "SELECT job_id FROM jobs WHERE job_id = %s FOR UPDATE",
                (job_id,),
            ).fetchone()
            if locked is None:
                return False
            row = conn.execute(
                """
                UPDATE jobs
                SET lease_token = NULL, lease_expires_at = NULL
                WHERE job_id = %s AND lease_token = %s::uuid
                RETURNING job_id
                """,
                (job_id, clean_token),
            ).fetchone()
            if row is not None:
                conn.execute("SELECT pg_notify(%s, %s)", (JOB_QUEUE_CHANNEL, job_id))
            return row is not None

    def charge_analysis(self, job_id: str, amount: int) -> str | None:
        assert self.billing is not None
        with self._connect() as conn:
            job = self._lock_job(conn, job_id)
            if job["status"] == "cancelled":
                raise JobStateConflictError("Job was cancelled")
            for key, scope in job["billing_pending"].items():
                if scope == "analysis":
                    return key

            user_id = job["user_id"]
            active_charge = conn.execute(
                """
                SELECT 1 FROM credit_ledger AS charge
                WHERE charge.user_id = %s AND charge.job_id = %s
                  AND charge.entry_type = 'charge' AND charge.reason = 'analysis'
                  AND NOT EXISTS (
                      SELECT 1 FROM credit_ledger AS refund
                      WHERE refund.user_id = charge.user_id AND refund.entry_type = 'refund'
                        AND refund.idempotency_key = 'refund:' || charge.idempotency_key
                  )
                LIMIT 1
                """,
                (user_id, job_id),
            ).fetchone()
            if active_charge is not None:
                return None

            key = f"analysis:{job_id}"
            if self.billing.get_entry(conn, user_id, key) is not None:
                key = f"{key}:{uuid.uuid4().hex[:12]}"
            self.billing.debit_many(conn, user_id, [Charge(amount, "analysis", key, job_id)])
            job["billing_pending"][key] = "analysis"
            self._write_pending(conn, job)
            return key

    def _charge_render_in_tx(
        self,
        conn: Connection,
        job: dict[str, Any],
        scopes: dict[str, str],
        amount: int,
        *,
        attempt: str,
        reason: str = "render",
    ) -> dict[str, str]:
        if self.billing is None or not job["user_id"]:
            return {}
        job_id = job["job_id"]
        keys = {clip_id: f"render:{job_id}:{clip_id}:{attempt}" for clip_id in scopes}
        self.billing.debit_many(conn, job["user_id"], [
            Charge(amount, reason, key, job_id, clip_id) for clip_id, key in keys.items()
        ])
        job["billing_pending"].update({key: scopes[clip_id] for clip_id, key in keys.items()})
        if keys:
            self._write_pending(conn, job)
        return keys

    def charge_render_batch(self, job_id: str, clip_ids: list[str], amount: int) -> dict[str, str]:
        """Keep existing charges for this batch and exchange any skipped clips for reserves."""
        with self._connect() as conn:
            job = self._lock_job(conn, job_id)
            if job["status"] == "cancelled":
                raise JobStateConflictError("Job was cancelled")
            assert self.billing is not None
            pending: dict[str, str] = {}
            for key, scope in job["billing_pending"].items():
                if scope == "render":
                    charge = self.billing.get_entry(conn, job["user_id"], key)
                    assert charge is not None
                    pending[key] = charge["clip_id"]
            wanted = set(clip_ids)
            obsolete = {key for key, clip_id in pending.items() if clip_id not in wanted}
            retained = {clip_id: key for key, clip_id in pending.items() if key not in obsolete}
            if obsolete:
                self._settle_billing_in_tx(conn, job, scopes={"render"}, keys=obsolete)
            added = self._charge_render_in_tx(
                conn, job, {clip_id: "render" for clip_id in clip_ids if clip_id not in retained},
                amount, attempt=uuid.uuid4().hex,
            )
            return retained | added

    def seed_analysis_drafts(
        self, job_id: str, drafts: list[dict[str, Any]], lease_token: str | None = None
    ) -> None:
        with self.locked_job(job_id) as (conn, job):
            if job["status"] == "cancelled" or (
                lease_token is not None and not self._verify_job_lease_in_tx(conn, job_id, lease_token)
            ):
                raise JobLeaseLostError(f"Cannot seal analysis for job '{job_id}'")
            for clip in drafts:
                conn.execute(
                    """
                    INSERT INTO job_clips (
                        job_id, clip_id, user_id, title, hook, reason, virality_score,
                        is_heatmap_peak, duration_sec, social_caption, hashtags, video_key,
                        subtitle_key, render_status, revision_id, created_at, updated_at
                    ) VALUES (
                        %(job_id)s, %(clip_id)s, %(user_id)s, %(title)s, %(hook)s, %(reason)s,
                        %(virality_score)s, %(is_heatmap_peak)s, %(duration_sec)s, %(social_caption)s,
                        %(hashtags)s, '', '', 'draft', %(revision)s, %(now)s, %(now)s
                    ) ON CONFLICT (job_id, clip_id) DO NOTHING
                    """,
                    {**clip, "job_id": job_id, "user_id": job["user_id"], "now": _utc_now(),
                     "hashtags": Jsonb(clip["hashtags"]), "revision": uuid.uuid4().hex},
                )
            conn.execute("UPDATE jobs SET analysis_status = 'completed' WHERE job_id = %s", (job_id,))

    def update_analysis_status(self, job_id: str, status: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """UPDATE jobs SET analysis_status = %s WHERE job_id = %s
                   AND status <> 'cancelled' AND analysis_status <> 'completed'""",
                (status, job_id),
            )

    def seal_source(self, job_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """UPDATE jobs SET source_version = source_version + 1
                   WHERE job_id = %s AND status <> 'cancelled' AND source_version = 1""",
                (job_id,),
            )

    def pause_auto_export(self, job_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """UPDATE jobs SET status = 'awaiting_selection', updated_at = %s,
                       telemetry = telemetry || '{"auto_export_paused_reason":"insufficient_credits"}'::jsonb
                   WHERE job_id = %s AND status <> 'cancelled'""",
                (_utc_now(), job_id),
            )

    def select_clips_for_render(
        self,
        job_id: str,
        clip_ids: list[str],
        price: Callable[[OutputResolution], int],
        *,
        auto: bool = False,
        lease_token: str | None = None,
    ) -> list[str]:
        """Freeze and fund each selection and publish its queue entries in one transaction."""
        with self.locked_job(job_id) as (conn, job):
            if lease_token is not None and not self._verify_job_lease_in_tx(conn, job_id, lease_token):
                raise JobLeaseLostError(f"Lost active lease for job '{job_id}'")
            if auto:
                allowed = job["analysis_status"] == "completed" and job["status"] == "running"
            else:
                allowed = job["status"] == "awaiting_selection" or (
                    job["status"] == "failed" and job["analysis_status"] == "completed"
                )
            if not allowed:
                raise JobStateConflictError("Job is not awaiting clip selection")
            cfg = JobConfig.model_validate(_parse_job_config(job["job_config"]))
            queue_ids = []
            for clip_id in clip_ids:
                clip = conn.execute(
                    "SELECT * FROM job_clips WHERE job_id = %s AND clip_id = %s", (job_id, clip_id)
                ).fetchone()
                if clip is None:
                    raise ClipRecordNotFoundError(f"Clip '{clip_id}' has no persisted clip record")
                item = self._queue_clip_export_in_tx(conn, job, clip, cfg, "clip_fetcher", price)
                queue_ids.append(item["queue_id"])
            if not auto:
                cfg.selected_clip_ids = clip_ids
            conn.execute(
                """UPDATE jobs SET job_config = %s, status = 'running', updated_at = %s,
                       telemetry = telemetry - 'auto_export_paused_reason' WHERE job_id = %s""",
                (Jsonb(cfg.model_dump()), _utc_now(), job_id),
            )
            return queue_ids

    def _queue_clip_export_in_tx(
        self,
        conn: Connection,
        job: dict[str, Any],
        clip: dict[str, Any],
        cfg: JobConfig,
        start_block: str,
        price: Callable[[OutputResolution], int] | None,
        *,
        rerender: bool = False,
        now: str | None = None,
    ) -> dict[str, Any]:
        ts = now or _utc_now()
        job_id, clip_id = job["job_id"], clip["clip_id"]
        export_id = uuid.uuid4().hex
        action = f"rerender_clip:{clip_id}:{start_block}" if rerender else f"export_clip:{clip_id}:{export_id}"
        item = self._enqueue_in_tx(
            conn, job_id=job_id, action=action, preserve_job_status=True,
            now=ts, clip_id=clip_id, export_id=export_id,
        )
        if item["export_id"] != export_id:
            return item

        revision_id = clip["revision_id"]
        overrides = ClipOverrides.model_validate(clip["overrides"])
        resolution = overrides.output_resolution or cfg.output_resolution
        conn.execute(
            """INSERT INTO clip_revisions (revision_id, job_id, clip_id, overrides, created_at)
               VALUES (%s, %s, %s, %s, clock_timestamp()) ON CONFLICT (revision_id) DO NOTHING""",
            (revision_id, job_id, clip_id, Jsonb(clip["overrides"])),
        )
        amount = price(resolution) if price is not None else 0
        queue_id = item["queue_id"]
        keys = self._charge_render_in_tx(
            conn, job, {clip_id: queue_id}, amount, attempt=export_id,
            reason="rerender" if rerender else "render",
        ) if price is not None else {}
        conn.execute(
            """INSERT INTO clip_exports (
                export_id, job_id, clip_id, revision_id, queue_id, status,
                output_resolution, start_block, billing_key, credits_charged, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, 'queued', %s, %s, %s, %s,
                      clock_timestamp(), clock_timestamp())""",
            (export_id, job_id, clip_id, revision_id, queue_id, resolution, start_block,
             keys.get(clip_id), amount if keys else 0),
        )
        conn.execute("UPDATE job_queue SET render_resolution = %s WHERE queue_id = %s", (resolution, queue_id))
        item["render_resolution"] = resolution
        conn.execute(
            """UPDATE job_clips SET render_status = 'rendering', render_error = NULL, updated_at = %s
               WHERE job_id = %s AND clip_id = %s""",
            (ts, job_id, clip_id),
        )
        return item

    def _settle_billing_in_tx(
        self,
        conn: Connection,
        job: dict[str, Any],
        *,
        scopes: set[str],
        completed: set[str] | None = None,
        keys: set[str] | None = None,
    ) -> None:
        if self.billing is None:
            return
        pending = job["billing_pending"]
        settled = [
            key for key, scope in pending.items()
            if scope in scopes and (keys is None or key in keys)
        ]
        if not settled:
            return
        for key in settled:
            if completed is None or key not in completed:
                self.billing.refund_in_tx(conn, job["user_id"], key)
            del pending[key]
        self._write_pending(conn, job)

    def settle_billing(
        self, job_id: str, scopes: set[str], completed: set[str] | None = None
    ) -> None:
        with self._connect() as conn:
            job = self._lock_job(conn, job_id)
            self._settle_billing_in_tx(conn, job, scopes=scopes, completed=completed)

    def _settle_orphaned_billing(
        self,
        conn: Connection,
        job_id: str,
        completed_charges: Callable[[str], set[str]] | None,
    ) -> None:
        if self.billing is None:
            return
        job = self._lock_job(conn, job_id)
        if not job["billing_pending"]:
            return
        queued = conn.execute(
            """SELECT queue_id, action FROM job_queue WHERE job_id = %s
               AND (status = 'queued' OR (clip_id IS NOT NULL AND status = 'claimed'))""", (job_id,)
        ).fetchall()
        scopes = set(job["billing_pending"].values()) - {row["queue_id"] for row in queued}
        if any(row["action"] == "resume_from_clip_fetcher" for row in queued):
            scopes.discard("render")
        if scopes:
            completed = completed_charges(job_id) if completed_charges else set()
            self._settle_billing_in_tx(conn, job, scopes=scopes, completed=completed)

    def clear_all(self) -> None:
        """Reset job and cleanup tables in an isolated test database."""
        with self._connect() as conn:
            conn.execute("DELETE FROM jobs")
            conn.execute("DELETE FROM job_media_cleanup")

    def create_job(
        self,
        *,
        job_id: str,
        source_type: SourceType,
        source_uri: str,
        title: str | None,
        block_defaults: list[dict[str, Any]],
        min_clip_sec: float = 30.0,
        max_clip_sec: float = 75.0,
        user_id: str | None = None,
        job_config: JobConfig | dict[str, Any] | None = None,
        retention_hours: int = 72,
        expires_at: str | None = None,
        source_duration_sec: float | None = None,
        upload_fingerprint: str | None = None,
        conn: Connection | None = None,
    ) -> dict[str, Any]:
        """Insert a new job with `job_config` JSONB, `expires_at`, and 6 pending block rows."""
        validate_job_id(job_id)
        now = _utc_now()
        resolved_expires_at = expires_at or _utc_after_hours(retention_hours)
        if isinstance(job_config, JobConfig):
            cfg_dict = job_config.model_dump()
        elif isinstance(job_config, dict):
            cfg_dict = _parse_job_config(
                job_config, min_sec=min_clip_sec, max_sec=max_clip_sec
            )
        else:
            cfg_dict = JobConfig(
                min_clip_sec=min_clip_sec, max_clip_sec=max_clip_sec
            ).model_dump()

        eff_min = float(cfg_dict["min_clip_sec"])
        eff_max = float(cfg_dict["max_clip_sec"])
        cfg_json = json.dumps(cfg_dict)
        resolved_duration = (
            float(source_duration_sec) if source_duration_sec is not None else None
        )
        resolved_fingerprint = (
            str(upload_fingerprint).strip() or None
            if upload_fingerprint is not None
            else None
        )

        with (self._connect() if conn is None else nullcontext(conn)) as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, user_id, source_type, source_uri, title,
                    min_clip_sec, max_clip_sec, job_config, telemetry, status,
                    expires_at, source_duration_sec, upload_fingerprint,
                    created_at, updated_at
                )
                VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s::jsonb, '{}'::jsonb, 'created',
                    %s, %s, %s,
                    %s, %s
                )
                """,
                (
                    job_id,
                    user_id,
                    source_type,
                    source_uri,
                    title,
                    eff_min,
                    eff_max,
                    cfg_json,
                    resolved_expires_at,
                    resolved_duration,
                    resolved_fingerprint,
                    now,
                    now,
                ),
            )
            for meta in block_defaults:
                conn.execute(
                    """
                    INSERT INTO job_blocks (
                        job_id, block_name, status, adapter_name, mode,
                        output_artifact, duration_ms, error_message, updated_at
                    )
                    VALUES (%s, %s, 'pending', %s, %s, %s, NULL, NULL, %s)
                    """,
                    (
                        job_id,
                        meta["block_name"],
                        meta["active_adapter"],
                        meta["mode"],
                        meta["output_artifact"],
                        now,
                    ),
                )
            return self._hydrate_job(conn, self._lock_job(conn, job_id))

    def list_jobs(self, user_id: str | None = None) -> list[dict[str, Any]]:
        """Return jobs ordered newest first, optionally filtered strictly by `user_id`."""
        with self._connect() as conn:
            if user_id is not None and user_id.strip():
                rows = conn.execute(
                    "SELECT * FROM jobs WHERE user_id = %s ORDER BY created_at DESC, job_id DESC",
                    (user_id.strip(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM jobs ORDER BY created_at DESC, job_id DESC"
                ).fetchall()
            return [self._hydrate_job(conn, row) for row in rows]

    def list_jobs_page(
        self, *, user_id: str | None = None, limit: int = 50, cursor: str | None = None
    ) -> dict[str, Any]:
        """Return one page of jobs in descending creation order."""
        filters = []
        params: list[str | int] = []
        if user_id is not None:
            filters.append("user_id = %s")
            params.append(user_id)
        if cursor is not None:
            anchor = decode_pagination_cursor(cursor, expected_kind="jobs")
            filters.append("(created_at, job_id) < (%s, %s)")
            params.extend((anchor["created_at"], anchor["job_id"]))
        where = " WHERE " + " AND ".join(filters) if filters else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM jobs{where} ORDER BY created_at DESC, job_id DESC LIMIT %s",
                (*params, limit + 1),
            ).fetchall()
            jobs = [self._hydrate_job(conn, row) for row in rows[:limit]]

        has_more = len(rows) > limit
        next_cursor = None
        if has_more:
            last = rows[limit - 1]
            next_cursor = encode_pagination_cursor(
                "jobs", created_at=last["created_at"], job_id=last["job_id"]
            )
        return {"jobs": jobs, "limit": limit, "has_more": has_more, "next_cursor": next_cursor}

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        """Fetch a single job, its 6 ordered block states, and any persisted `job_clips`."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE job_id = %s", (job_id,)
            ).fetchone()
            if row is None:
                return None
            return self._hydrate_job(conn, row)

    def get_job_for_user(self, job_id: str, user_id: str) -> dict[str, Any] | None:
        """Fetch a single job strictly owned by `user_id`."""
        clean_uid = (user_id or "").strip()
        if not clean_uid:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE job_id = %s AND user_id = %s",
                (job_id, clean_uid),
            ).fetchone()
            if row is None:
                return None
            return self._hydrate_job(conn, row)

    def has_active_job_for_user(
        self, user_id: str, *, exclude_job_id: str | None = None
    ) -> bool:
        """Return True if `user_id` already has another job in `queued` or `running` status."""
        clean_uid = (user_id or "").strip()
        if not clean_uid:
            return False
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM jobs
                WHERE user_id = %s
                  AND status IN ('queued', 'running')
                  AND (%s::text IS NULL OR job_id != %s)
                LIMIT 1
                """,
                (clean_uid, exclude_job_id, exclude_job_id),
            ).fetchone()
            return row is not None

    def has_active_duplicate_submission(
        self, user_id: str, source_uri: str, *, window_sec: int = 15
    ) -> bool:
        """Return True if `user_id` already has an active or very recent duplicate submission for `source_uri`."""
        clean_uid = (user_id or "").strip()
        clean_uri = (source_uri or "").strip()
        if not clean_uid or not clean_uri:
            return False
        recent_cutoff = (
            datetime.now(timezone.utc) - timedelta(seconds=max(1, window_sec))
        ).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM jobs
                WHERE user_id = %s
                  AND source_uri = %s
                  AND (
                    status IN ('queued', 'running', 'awaiting_selection')
                    OR (status = 'created' AND created_at >= %s)
                  )
                LIMIT 1
                """,
                (clean_uid, clean_uri, recent_cutoff),
            ).fetchone()
            return row is not None

    def find_active_job_by_source(
        self,
        source_uri: str,
        *,
        user_id: str | None = None,
        created_window_sec: int = 600,
        normalizer: Callable[[str], str] | None = None,
        upload_fingerprint: str | None = None,
        conn: Connection | None = None,
    ) -> dict[str, Any] | None:
        """Return the newest active job matching `source_uri` (scoped to `user_id` or anonymous).

        For `uploaded_media`, deduplication ONLY triggers when `upload_fingerprint` is explicitly
        provided and matches the stored fingerprint so two distinct local files sharing a filename
        are never collapsed.
        """
        clean_uri = (source_uri or "").strip()
        if not clean_uri:
            return None
        target = normalizer(clean_uri) if normalizer else clean_uri
        clean_uid = (user_id or "").strip() or None
        clean_fp = (upload_fingerprint or "").strip() or None
        recent_cutoff = (
            datetime.now(timezone.utc) - timedelta(seconds=max(1, created_window_sec))
        ).isoformat()
        with (self._connect() if conn is None else nullcontext(conn)) as conn:
            if clean_uid is None:
                rows = conn.execute(
                    """
                    SELECT * FROM jobs
                    WHERE user_id IS NULL
                      AND (
                        status IN ('queued', 'running', 'awaiting_selection')
                        OR (status = 'created' AND created_at >= %s)
                      )
                    ORDER BY created_at DESC
                    """,
                    (recent_cutoff,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM jobs
                    WHERE user_id = %s
                      AND (
                        status IN ('queued', 'running', 'awaiting_selection')
                        OR (status = 'created' AND created_at >= %s)
                      )
                    ORDER BY created_at DESC
                    """,
                    (clean_uid, recent_cutoff),
                ).fetchall()
            for row in rows:
                row_uri = str(row.get("source_uri") or "").strip()
                row_norm = normalizer(row_uri) if normalizer else row_uri
                if row.get("source_type") == "uploaded_media":
                    row_fp = (row.get("upload_fingerprint") or "").strip() or None
                    if clean_fp is not None and row_fp == clean_fp and row_norm == target:
                        return self._hydrate_job(conn, row)
                    continue
                if row_norm == target:
                    return self._hydrate_job(conn, row)
            return None

    def update_job_config(
        self, job_id: str, job_config: JobConfig | dict[str, Any]
    ) -> dict[str, Any] | None:
        """Update `job_config` JSONB on an existing job."""
        now = _utc_now()
        cfg_dict = (
            job_config.model_dump()
            if isinstance(job_config, JobConfig)
            else _parse_job_config(job_config)
        )
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET job_config = %s::jsonb, min_clip_sec = %s, max_clip_sec = %s, updated_at = %s
                WHERE job_id = %s
                """,
                (
                    json.dumps(cfg_dict),
                    float(cfg_dict["min_clip_sec"]),
                    float(cfg_dict["max_clip_sec"]),
                    now,
                    job_id,
                ),
            )
        return self.get_job(job_id)

    def update_job_telemetry(self, job_id: str, patch: dict[str, Any]) -> None:
        """Merge provider-neutral telemetry fields into `jobs.telemetry`."""
        if not patch:
            return
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET telemetry = COALESCE(telemetry, '{}'::jsonb) || %s::jsonb,
                    updated_at = %s
                WHERE job_id = %s
                """,
                (json.dumps(patch), now, job_id),
            )

    def update_block_state(
        self,
        *,
        job_id: str,
        block_name: str,
        status: BlockRunStatus,
        adapter_name: str | None = None,
        mode: str | None = None,
        output_artifact: str | None = None,
        duration_ms: int | None = None,
        error_message: str | None = None,
    ) -> None:
        """Update one block's status and refresh the parent job timestamp."""
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET updated_at = %s WHERE job_id = %s",
                (now, job_id),
            )
            conn.execute(
                """
                UPDATE job_blocks
                SET status = %s,
                    adapter_name = COALESCE(%s, adapter_name),
                    mode = COALESCE(%s, mode),
                    output_artifact = COALESCE(%s, output_artifact),
                    duration_ms = COALESCE(%s, duration_ms),
                    error_message = %s,
                    updated_at = %s
                WHERE job_id = %s AND block_name = %s
                """,
                (
                    status,
                    adapter_name,
                    mode,
                    output_artifact,
                    duration_ms,
                    error_message,
                    now,
                    job_id,
                    block_name,
                ),
            )

    def update_job_status(self, job_id: str, status: str, *, unless_cancelled: bool = False) -> None:
        """Update the aggregate job status."""
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE jobs SET status = %s, updated_at = %s
                WHERE job_id = %s AND (NOT %s OR status <> 'cancelled')
                """,
                (status, now, job_id, unless_cancelled),
            )

    def update_job_title(self, job_id: str, title: str) -> None:
        """Update the job title (e.g., backfilled from Block 1 metadata)."""
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET title = %s, updated_at = %s WHERE job_id = %s",
                (title, now, job_id),
            )

    @staticmethod
    def _normalize_clip_row(row: dict[str, Any]) -> dict[str, Any]:
        d = dict(row)
        d["hashtags"] = _parse_json_obj(d.get("hashtags"), [])
        d["overrides"] = _parse_json_obj(d.get("overrides"), {})
        d["is_heatmap_peak"] = bool(d.get("is_heatmap_peak", False))
        d["render_status"] = str(d.get("render_status") or "ready")
        d["revision_id"] = str(d.get("revision_id") or "")
        d.setdefault("poster_key", None)
        d.setdefault("exported_revision_id", None)
        d.setdefault("exports", [])
        d.setdefault("latest_export", None)
        d["head_revision_id"] = d["revision_id"]
        d["has_unrendered_edits"] = bool(
            d.get("exported_revision_id") and d["revision_id"] != d["exported_revision_id"]
        )
        return d

    def save_job_clips(
        self,
        job_id: str,
        user_id: str | None,
        clips: list[dict[str, Any]],
        *,
        lease_token: str | None = None,
    ) -> list[dict[str, Any]]:
        """Persist fast-history summary rows in `job_clips` for `job_id`."""
        now = _utc_now()
        with self._connect() as conn:
            conn.execute("SELECT job_id FROM jobs WHERE job_id = %s FOR UPDATE", (job_id,))
            if lease_token is not None and not self._verify_job_lease_in_tx(conn, job_id, lease_token):
                raise JobLeaseLostError(f"Lost active lease for job '{job_id}' before saving clips")
            conn.execute("DELETE FROM job_clips WHERE job_id = %s", (job_id,))
            for clip in clips:
                hashtags = clip.get("hashtags") or []
                overrides = clip.get("overrides") or {}
                created_at = str(clip.get("created_at") or now)
                updated_at = str(clip.get("updated_at") or now)
                revision_id = str(clip.get("revision_id") or uuid.uuid4().hex)
                conn.execute(
                    """
                    INSERT INTO job_clips (
                        clip_id, job_id, user_id, title, hook, reason, virality_score,
                        is_heatmap_peak, duration_sec, video_key, subtitle_key, poster_key,
                        social_caption, hashtags, file_size_bytes, overrides,
                        render_status, render_error, revision_id, created_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s, %s, %s, %s, %s)
                    """,
                    (
                        str(clip["clip_id"]),
                        job_id,
                        user_id,
                        str(clip.get("title") or clip["clip_id"]),
                        str(clip.get("hook") or ""),
                        clip.get("reason"),
                        int(clip.get("virality_score") or 0),
                        bool(clip.get("is_heatmap_peak", False)),
                        float(clip.get("duration_sec") or 0.0),
                        str(clip["video_key"]),
                        str(clip["subtitle_key"]),
                        clip.get("poster_key"),
                        clip.get("social_caption"),
                        json.dumps(list(hashtags)),
                        int(clip.get("file_size_bytes") or 0),
                        json.dumps(dict(overrides)),
                        str(clip.get("render_status") or "ready"),
                        clip.get("render_error"),
                        revision_id,
                        created_at,
                        updated_at,
                    ),
                )
        return self.list_job_clips(job_id=job_id)

    @staticmethod
    def _attach_clip_exports(
        conn: Connection, clips: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        if not clips:
            return clips
        by_clip: dict[tuple[str, str], list[dict[str, Any]]] = {}
        rows = conn.execute(
            """SELECT * FROM clip_exports WHERE job_id = ANY(%s)
               ORDER BY created_at DESC, export_id DESC""",
            (list({clip["job_id"] for clip in clips}),),
        ).fetchall()
        for row in rows:
            by_clip.setdefault((row["job_id"], row["clip_id"]), []).append({
                key: value.isoformat() if isinstance(value, datetime) else value
                for key, value in row.items()
            })
        for clip in clips:
            exports = by_clip.get((clip["job_id"], clip["clip_id"]), [])
            clip["exports"] = exports
            clip["latest_export"] = exports[0] if exports else None
        return clips

    def get_job_clip(self, job_id: str, clip_id: str) -> dict[str, Any] | None:
        """Fetch a single clip summary row from `job_clips`."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM job_clips WHERE job_id = %s AND clip_id = %s",
                (job_id, clip_id),
            ).fetchone()
            return self._attach_clip_exports(conn, [self._normalize_clip_row(dict(row))])[0] if row else None

    @staticmethod
    def _has_queued_clip_rerender(
        conn: psycopg.Connection[dict[str, Any]], job_id: str, clip_id: str
    ) -> bool:
        return conn.execute(
            """
            SELECT 1 FROM job_queue
            WHERE job_id = %s AND status = 'queued' AND (clip_id = %s OR starts_with(action, %s))
            LIMIT 1
            """,
            (job_id, clip_id, f"rerender_clip:{clip_id}:"),
        ).fetchone() is not None

    def upsert_job_clip(
        self,
        job_id: str,
        user_id: str | None,
        clip: dict[str, Any],
        *,
        preserve_rendering_if_queued: bool = False,
        lease_token: str | None = None,
    ) -> dict[str, Any]:
        """Insert or update a single clip row in `job_clips` without deleting sibling clips."""
        now = _utc_now()
        clip_id = str(clip["clip_id"])
        hashtags = clip.get("hashtags") or []
        has_explicit_overrides = "overrides" in clip and clip["overrides"] is not None
        update_overrides = (
            "overrides = EXCLUDED.overrides, revision_id = EXCLUDED.revision_id,"
            if has_explicit_overrides else ""
        )
        render_status = str(clip.get("render_status") or "ready")
        render_error = clip.get("render_error")
        revision_id = str(clip.get("revision_id") or uuid.uuid4().hex)
        created_at = str(clip.get("created_at") or now)
        updated_at = str(clip.get("updated_at") or now)
        with self._connect() as conn:
            conn.execute("SELECT job_id FROM jobs WHERE job_id = %s FOR UPDATE", (job_id,))
            if lease_token is not None and not self._verify_job_lease_in_tx(conn, job_id, lease_token):
                raise JobLeaseLostError(f"Lost active lease for job '{job_id}' before upserting clip '{clip_id}'")
            if preserve_rendering_if_queued and self._has_queued_clip_rerender(conn, job_id, clip_id):
                render_status, render_error = "rendering", None
            conn.execute(
                f"""
                INSERT INTO job_clips (
                    clip_id, job_id, user_id, title, hook, reason, virality_score,
                    is_heatmap_peak, duration_sec, video_key, subtitle_key, poster_key,
                    social_caption, hashtags, file_size_bytes, overrides,
                    render_status, render_error, revision_id, created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s, %s, %s, %s, %s)
                ON CONFLICT (job_id, clip_id) DO UPDATE SET
                    user_id = COALESCE(EXCLUDED.user_id, job_clips.user_id),
                    title = EXCLUDED.title,
                    hook = EXCLUDED.hook,
                    reason = COALESCE(EXCLUDED.reason, job_clips.reason),
                    virality_score = EXCLUDED.virality_score,
                    is_heatmap_peak = EXCLUDED.is_heatmap_peak,
                    duration_sec = EXCLUDED.duration_sec,
                    video_key = EXCLUDED.video_key,
                    subtitle_key = EXCLUDED.subtitle_key,
                    poster_key = EXCLUDED.poster_key,
                    social_caption = COALESCE(EXCLUDED.social_caption, job_clips.social_caption),
                    hashtags = EXCLUDED.hashtags,
                    file_size_bytes = EXCLUDED.file_size_bytes,
                    {update_overrides}
                    render_status = EXCLUDED.render_status,
                    render_error = EXCLUDED.render_error,
                    updated_at = EXCLUDED.updated_at
                """,
                (
                    clip_id,
                    job_id,
                    user_id,
                    str(clip.get("title") or clip_id),
                    str(clip.get("hook") or ""),
                    clip.get("reason"),
                    int(clip.get("virality_score") or 0),
                    bool(clip.get("is_heatmap_peak", False)),
                    float(clip.get("duration_sec") or 0.0),
                    str(clip["video_key"]),
                    str(clip["subtitle_key"]),
                    clip.get("poster_key"),
                    clip.get("social_caption"),
                    json.dumps(list(hashtags)),
                    int(clip.get("file_size_bytes") or 0),
                    json.dumps(dict(clip["overrides"])) if has_explicit_overrides else "{}",
                    render_status,
                    render_error,
                    revision_id,
                    created_at,
                    updated_at,
                ),
            )
        row = self.get_job_clip(job_id, clip_id)
        assert row is not None
        return row

    def update_job_clip_render_state(
        self,
        job_id: str,
        clip_id: str,
        *,
        render_status: str,
        render_error: str | None = None,
        overrides: dict[str, Any] | None = None,
        preserve_rendering_if_queued: bool = False,
    ) -> dict[str, Any] | None:
        """Update `render_status`, `render_error`, and optionally `overrides` on a single clip."""
        now = _utc_now()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT job_id FROM jobs WHERE job_id = %s FOR UPDATE", (job_id,)
            ).fetchone()
            if row is None:
                return None
            if preserve_rendering_if_queued and self._has_queued_clip_rerender(conn, job_id, clip_id):
                render_status, render_error = "rendering", None
            if overrides is not None:
                conn.execute(
                    """
                    UPDATE job_clips
                    SET render_status = %s,
                        render_error = %s,
                        overrides = %s::jsonb,
                        revision_id = %s,
                        updated_at = %s
                    WHERE job_id = %s AND clip_id = %s
                    """,
                    (render_status, render_error, json.dumps(overrides), uuid.uuid4().hex, now, job_id, clip_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE job_clips
                    SET render_status = %s,
                        render_error = %s,
                        updated_at = %s
                    WHERE job_id = %s AND clip_id = %s
                    """,
                    (render_status, render_error, now, job_id, clip_id),
                )
        return self.get_job_clip(job_id, clip_id)

    def patch_job_clip_overrides(
        self,
        job_id: str,
        clip_id: str,
        merge_and_validate: Callable[[dict[str, Any]], dict[str, Any]],
        *,
        user_id: str | None = None,
        expected_head_revision_id: str | None = None,
        draft_defaults: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Merge overrides under the clip lock with optimistic concurrency and persistent draft upsert."""
        with self.locked_job(job_id, user_id=user_id) as (conn, job):
            row = conn.execute(
                "SELECT * FROM job_clips WHERE job_id = %s AND clip_id = %s FOR UPDATE",
                (job_id, clip_id),
            ).fetchone()
            now = _utc_now()
            new_revision_id = uuid.uuid4().hex
            if row is None:
                if draft_defaults is None:
                    raise ClipRecordNotFoundError(
                        f"Clip '{clip_id}' has no persisted clip record"
                    )
                if (
                    expected_head_revision_id is not None
                    and str(expected_head_revision_id).strip() != ""
                ):
                    raise RevisionConflictError("Clip was modified by another request")
                prev_overrides: dict[str, Any] = {}
                draft_seed: dict[str, Any] = {
                    "clip_id": clip_id,
                    "job_id": job_id,
                    "overrides": {},
                    "render_status": "draft",
                    "revision_id": "",
                }
                merged_overrides = merge_and_validate(draft_seed)
                hashtags = list(draft_defaults.get("hashtags") or [])
                inserted = conn.execute(
                    """
                    INSERT INTO job_clips (
                        clip_id, job_id, user_id, title, hook, reason, virality_score,
                        is_heatmap_peak, duration_sec, video_key, subtitle_key, poster_key,
                        social_caption, hashtags, file_size_bytes, overrides,
                        render_status, render_error, revision_id, created_at, updated_at
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s,
                        %s, %s::jsonb, %s, %s::jsonb,
                        %s, %s, %s, %s, %s
                    )
                    RETURNING *
                    """,
                    (
                        clip_id,
                        job_id,
                        draft_defaults.get("user_id")
                        if draft_defaults.get("user_id") is not None
                        else job.get("user_id"),
                        str(draft_defaults.get("title") or clip_id),
                        str(draft_defaults.get("hook") or ""),
                        draft_defaults.get("reason"),
                        int(draft_defaults.get("virality_score") or 0),
                        bool(draft_defaults.get("is_heatmap_peak", False)),
                        float(draft_defaults.get("duration_sec") or 0.0),
                        str(draft_defaults.get("video_key") or ""),
                        str(draft_defaults.get("subtitle_key") or ""),
                        draft_defaults.get("poster_key"),
                        draft_defaults.get("social_caption"),
                        json.dumps(hashtags),
                        int(draft_defaults.get("file_size_bytes") or 0),
                        json.dumps(merged_overrides),
                        "draft",
                        None,
                        new_revision_id,
                        now,
                        now,
                    ),
                ).fetchone()
                assert inserted is not None
                return prev_overrides, self._normalize_clip_row(dict(inserted))

            normalized = self._normalize_clip_row(dict(row))
            if expected_head_revision_id is not None and str(normalized.get("revision_id") or "") != str(expected_head_revision_id):
                raise RevisionConflictError("Clip was modified by another request")
            prev_overrides = dict(normalized.get("overrides") or {})
            merged_overrides = merge_and_validate(normalized)
            updated = conn.execute(
                """
                UPDATE job_clips
                SET overrides = %s::jsonb, revision_id = %s, updated_at = %s
                WHERE job_id = %s AND clip_id = %s
                RETURNING *
                """,
                (json.dumps(merged_overrides), new_revision_id, now, job_id, clip_id),
            ).fetchone()
            assert updated is not None
            return prev_overrides, self._normalize_clip_row(dict(updated))

    def list_job_clips(
        self, *, job_id: str | None = None, user_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Query `job_clips` fast-history rows directly from PostgreSQL."""
        with self._connect() as conn:
            if job_id and user_id:
                rows = conn.execute(
                    "SELECT * FROM job_clips WHERE job_id = %s AND user_id = %s ORDER BY clip_id ASC",
                    (job_id, user_id),
                ).fetchall()
            elif job_id:
                rows = conn.execute(
                    "SELECT * FROM job_clips WHERE job_id = %s ORDER BY clip_id ASC",
                    (job_id,),
                ).fetchall()
            elif user_id:
                rows = conn.execute(
                    "SELECT * FROM job_clips WHERE user_id = %s "
                    "ORDER BY created_at DESC, job_id DESC, clip_id DESC",
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM job_clips ORDER BY created_at DESC, job_id DESC, clip_id DESC"
                ).fetchall()
            return self._attach_clip_exports(conn, [self._normalize_clip_row(dict(r)) for r in rows])

    def list_job_clips_page(
        self,
        *,
        job_id: str | None = None,
        user_id: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Return one page of user-wide or job-scoped clip history."""
        filters = []
        params: list[str | int] = []
        if user_id is not None:
            filters.append("user_id = %s")
            params.append(user_id)

        kind = "job_clips" if job_id is not None else "clips"
        anchor = (
            decode_pagination_cursor(cursor, expected_kind=kind, job_id=job_id)
            if cursor is not None else None
        )
        if job_id is not None:
            order = "clip_id ASC"
            filters.append("job_id = %s")
            params.append(job_id)
            if anchor is not None:
                filters.append("clip_id > %s")
                params.append(anchor["clip_id"])
        else:
            order = "created_at DESC, job_id DESC, clip_id DESC"
            if anchor is not None:
                filters.append("(created_at, job_id, clip_id) < (%s, %s, %s)")
                params.extend((anchor["created_at"], anchor["job_id"], anchor["clip_id"]))

        where = " WHERE " + " AND ".join(filters) if filters else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM job_clips{where} ORDER BY {order} LIMIT %s",
                (*params, limit + 1),
            ).fetchall()
            clips = self._attach_clip_exports(
                conn, [self._normalize_clip_row(dict(row)) for row in rows[:limit]]
            )

        has_more = len(rows) > limit
        next_cursor = None
        if has_more:
            last = rows[limit - 1]
            next_cursor = encode_pagination_cursor(
                kind, created_at=last["created_at"], job_id=last["job_id"], clip_id=last["clip_id"]
            )
        return {"clips": clips, "limit": limit, "has_more": has_more, "next_cursor": next_cursor}

    def delete_job(self, job_id: str) -> bool:
        """Delete a job and cascade its block, queue, and clip rows. Returns True if deleted."""
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM jobs WHERE job_id = %s", (job_id,)
            )
            return (cur.rowcount or 0) > 0

    def delete_job_if_inactive(
        self,
        job_id: str,
        *,
        in_memory_active: bool = False,
        is_live: Callable[[str], bool] | None = None,
        user_id: str | None = None,
        cleanup_location: str | None = None,
        r2: bool = False,
        before_delete: Callable[[Connection, str], None] | None = None,
    ) -> bool:
        """Check activity, settle billing and hand off media under the parent lock."""
        if user_id is not None:
            user_id = user_id.strip()
            if not user_id:
                return False
        try:
            with self.locked_job(job_id, user_id=user_id) as (conn, row):
                self._assert_job_inactive(conn, row, is_live or (lambda _: in_memory_active))
                self._settle_billing_in_tx(conn, row, scopes=set(row["billing_pending"].values()))
                if cleanup_location is not None:
                    self._enqueue_media_cleanup(conn, row, cleanup_location, r2=r2)
                if before_delete is not None:
                    before_delete(conn, job_id)
                conn.execute("DELETE FROM jobs WHERE job_id = %s", (job_id,))
                return True
        except JobRecordNotFoundError:
            return False

    @staticmethod
    def _fail_orphaned_clip_renders(
        conn: psycopg.Connection[dict[str, Any]], job_ids: list[str], reason: str, now: str
    ) -> set[str]:
        rows = conn.execute(
            """
            UPDATE job_clips jc
            SET render_status = 'failed',
                render_error = COALESCE(jc.render_error, %s),
                updated_at = %s
            WHERE jc.job_id = ANY(%s) AND jc.render_status = 'rendering'
              AND NOT EXISTS (
                  SELECT 1 FROM job_queue jq
                  WHERE jq.job_id = jc.job_id AND (
                      (jq.clip_id = jc.clip_id AND jq.status IN ('queued', 'claimed'))
                      OR (jq.status = 'queued' AND starts_with(jq.action, 'rerender_clip:' || jc.clip_id || ':'))
                    )
              )
            RETURNING jc.job_id
            """,
            (reason, now, job_ids),
        ).fetchall()
        return {row["job_id"] for row in rows}

    def _expire_clip_leases(
        self, reason: str, limit: int | None = None, excluded: set[str] | None = None
    ) -> set[str]:
        recovered: set[str] = set()
        with self._connect() as conn:
            jobs = conn.execute(
                """
                SELECT j.* FROM jobs j WHERE j.job_id <> ALL(%s) AND EXISTS (
                    SELECT 1 FROM job_queue q WHERE q.job_id = j.job_id
                      AND q.clip_id IS NOT NULL AND q.status = 'claimed'
                      AND q.lease_expires_at <= clock_timestamp()
                )
                ORDER BY j.job_id LIMIT %s FOR UPDATE OF j SKIP LOCKED
                """,
                (sorted(excluded or ()), limit),
            ).fetchall()
            for job in jobs:
                expired = conn.execute(
                    """
                    SELECT * FROM job_queue WHERE job_id = %s AND clip_id IS NOT NULL
                      AND status = 'claimed' AND lease_expires_at <= clock_timestamp()
                    FOR UPDATE
                    """,
                    (job["job_id"],),
                ).fetchall()
                for item in expired:
                    self.finish_clip_export_in_tx(
                        conn, job, item, error=reason, error_code="lease_expired"
                    )
                    recovered.add(job["job_id"])
        return recovered

    def recover_orphaned_jobs(
        self,
        reason: str = "Interrupted by server restart",
        *,
        completed_charges: Callable[[str], set[str]] | None = None,
        batch_size: int = 200,
        on_recovered: Callable[[str], object] | None = None,
    ) -> int:
        """Recover expired-lease and legacy unleased orphaned jobs without touching active leases."""
        now = _utc_now()
        limit = max(1, int(batch_size))
        recovered_ids = self._expire_clip_leases(reason, limit)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT job_id, lease_token
                FROM jobs
                WHERE (lease_token IS NOT NULL AND lease_expires_at <= clock_timestamp())
                   OR (
                       lease_token IS NULL
                       AND NOT EXISTS (
                           SELECT 1 FROM job_queue q WHERE q.job_id = jobs.job_id
                             AND q.clip_id IS NOT NULL AND q.status IN ('queued', 'claimed')
                       )
                       AND (
                           status = 'running'
                           OR job_id IN (SELECT job_id FROM job_blocks WHERE status = 'running')
                           OR job_id IN (SELECT job_id FROM job_clips WHERE render_status = 'rendering')
                           OR job_id IN (SELECT job_id FROM job_queue WHERE status = 'claimed')
                       )
                   )
                ORDER BY lease_expires_at NULLS LAST, job_id
                LIMIT %s
                FOR UPDATE SKIP LOCKED
                """,
                (limit,),
            ).fetchall()
            for row in rows:
                job_id = row["job_id"]
                expired_token = row["lease_token"]
                if expired_token is not None:
                    cleared = conn.execute(
                        """
                        UPDATE jobs
                        SET lease_token = NULL,
                            lease_expires_at = NULL,
                            status = CASE WHEN status IN ('running', 'queued') AND NOT EXISTS (
                                SELECT 1 FROM job_queue q WHERE q.job_id = jobs.job_id
                                  AND q.clip_id IS NOT NULL AND q.status IN ('queued', 'claimed')
                            ) THEN 'failed' ELSE status END,
                            analysis_status = CASE WHEN analysis_status = 'running'
                                THEN 'failed' ELSE analysis_status END,
                            updated_at = %s
                        WHERE job_id = %s
                          AND lease_token = %s
                          AND lease_expires_at <= clock_timestamp()
                        RETURNING job_id
                        """,
                        (now, job_id, expired_token),
                    ).fetchone()
                    if cleared is None:
                        continue
                    conn.execute(
                        """
                        UPDATE job_queue
                        SET status = 'failed',
                            error_message = COALESCE(error_message, %s),
                            updated_at = %s, lease_token = NULL, lease_expires_at = NULL
                        WHERE job_id = %s AND status = 'claimed' AND clip_id IS NULL
                        """,
                        (reason, now, job_id),
                    )
                    conn.execute(
                        """
                        UPDATE job_blocks
                        SET status = 'failed',
                            error_message = COALESCE(error_message, %s),
                            updated_at = %s
                        WHERE job_id = %s AND status = 'running'
                        """,
                        (reason, now, job_id),
                    )
                    self._fail_orphaned_clip_renders(conn, [job_id], reason, now)
                    self._settle_orphaned_billing(conn, job_id, completed_charges)
                    recovered_ids.add(job_id)
                else:
                    blocks = conn.execute(
                        """
                        UPDATE job_blocks
                        SET status = 'failed',
                            error_message = COALESCE(error_message, %s),
                            updated_at = %s
                        WHERE job_id = %s AND status = 'running'
                        """,
                        (reason, now, job_id),
                    )
                    clips = self._fail_orphaned_clip_renders(conn, [job_id], reason, now)
                    queue_rows = conn.execute(
                        """
                        UPDATE job_queue
                        SET status = 'failed',
                            error_message = COALESCE(error_message, %s),
                            updated_at = %s, lease_token = NULL, lease_expires_at = NULL
                        WHERE job_id = %s AND status = 'claimed' AND clip_id IS NULL
                        RETURNING job_id
                        """,
                        (reason, now, job_id),
                    ).fetchall()
                    job_rows = conn.execute(
                        """
                        UPDATE jobs
                        SET status = 'failed',
                            analysis_status = CASE WHEN analysis_status = 'running'
                                THEN 'failed' ELSE analysis_status END,
                            updated_at = %s
                        WHERE job_id = %s AND status = 'running' AND lease_token IS NULL
                        RETURNING job_id
                        """,
                        (now, job_id),
                    ).fetchall()
                    if clips or queue_rows or job_rows:
                        recovered_ids.add(job_id)
                    elif blocks.rowcount:
                        pass
                    self._settle_orphaned_billing(conn, job_id, completed_charges)
        if on_recovered is not None:
            for job_id in sorted(recovered_ids):
                on_recovered(job_id)
        return len(recovered_ids)

    def reconcile_stale_jobs(
        self,
        *,
        stale_after_sec: int,
        exclude_job_ids: set[str] | frozenset[str] = frozenset(),
        is_live: Callable[[str], bool] | None = None,
        reason: str = "Interrupted: stale running job reconciled",
        completed_charges: Callable[[str], set[str]] | None = None,
    ) -> list[str]:
        """Reconcile expired-lease jobs and aged unleased orphans without touching active leases."""
        now = _utc_now()
        cutoff = (
            datetime.now(timezone.utc) - timedelta(seconds=max(1, int(stale_after_sec)))
        ).isoformat()
        excluded = set(exclude_job_ids)
        reconciled = sorted(self._expire_clip_leases(reason, excluded=excluded))
        with self._connect() as conn:
            expired_rows = conn.execute(
                """
                SELECT job_id
                FROM jobs
                WHERE lease_token IS NOT NULL AND lease_expires_at <= clock_timestamp()
                ORDER BY lease_expires_at ASC, job_id ASC
                """
            ).fetchall()
            legacy_rows = conn.execute(
                """
                SELECT job_id FROM jobs
                WHERE lease_token IS NULL AND status = 'running' AND updated_at < %s
                UNION
                SELECT q.job_id FROM job_queue q
                JOIN jobs j ON j.job_id = q.job_id
                WHERE j.lease_token IS NULL AND q.status = 'claimed' AND q.updated_at < %s
                UNION
                SELECT c.job_id FROM job_clips c
                JOIN jobs j ON j.job_id = c.job_id
                WHERE j.lease_token IS NULL AND c.render_status = 'rendering'
                  AND COALESCE(c.updated_at, c.created_at) < %s
                """,
                (cutoff, cutoff, cutoff),
            ).fetchall()
            candidate_ids = {row["job_id"] for row in expired_rows} | {
                row["job_id"] for row in legacy_rows
            }
            for jid in sorted(candidate_ids):
                if jid in excluded:
                    continue
                row = conn.execute(
                    """
                    SELECT job_id, lease_token,
                           EXISTS (
                               SELECT 1 FROM job_queue q WHERE q.job_id = jobs.job_id
                                 AND q.clip_id IS NOT NULL AND q.status IN ('queued', 'claimed')
                           ) AS has_clip_work,
                           (lease_token IS NOT NULL AND lease_expires_at > clock_timestamp()) AS has_active_lease,
                           (lease_token IS NOT NULL AND lease_expires_at <= clock_timestamp()) AS has_expired_lease
                    FROM jobs
                    WHERE job_id = %s
                    FOR UPDATE SKIP LOCKED
                    """,
                    (jid,),
                ).fetchone()
                if row is None or row["has_active_lease"]:
                    continue

                if row["has_clip_work"] and not row["has_expired_lease"]:
                    continue
                if row["has_expired_lease"]:
                    cleared = conn.execute(
                        """
                        UPDATE jobs
                        SET lease_token = NULL,
                            lease_expires_at = NULL,
                            status = CASE WHEN status IN ('running', 'queued') AND NOT EXISTS (
                                SELECT 1 FROM job_queue q WHERE q.job_id = jobs.job_id
                                  AND q.clip_id IS NOT NULL AND q.status IN ('queued', 'claimed')
                            ) THEN 'failed' ELSE status END,
                            analysis_status = CASE WHEN analysis_status = 'running'
                                THEN 'failed' ELSE analysis_status END,
                            updated_at = %s
                        WHERE job_id = %s
                          AND lease_token = %s
                          AND lease_expires_at <= clock_timestamp()
                        RETURNING job_id
                        """,
                        (now, jid, row["lease_token"]),
                    ).fetchone()
                    if cleared is None:
                        continue
                    conn.execute(
                        """
                        UPDATE job_blocks
                        SET status = 'failed',
                            error_message = COALESCE(error_message, %s),
                            updated_at = %s
                        WHERE job_id = %s AND status = 'running'
                        """,
                        (reason, now, jid),
                    )
                    self._fail_orphaned_clip_renders(conn, [jid], reason, now)
                    conn.execute(
                        """
                        UPDATE job_queue
                        SET status = 'failed',
                            error_message = COALESCE(error_message, %s),
                            updated_at = %s, lease_token = NULL, lease_expires_at = NULL
                        WHERE job_id = %s AND status = 'claimed' AND clip_id IS NULL
                        """,
                        (reason, now, jid),
                    )
                    self._settle_orphaned_billing(conn, jid, completed_charges)
                    reconciled.append(jid)
                else:
                    if is_live is not None and is_live(jid):
                        continue
                    blocks = conn.execute(
                        """
                        UPDATE job_blocks
                        SET status = 'failed',
                            error_message = COALESCE(error_message, %s),
                            updated_at = %s
                        WHERE job_id = %s AND status = 'running'
                        """,
                        (reason, now, jid),
                    )
                    clips = self._fail_orphaned_clip_renders(conn, [jid], reason, now)
                    queue_cur = conn.execute(
                        """
                        UPDATE job_queue
                        SET status = 'failed',
                            error_message = COALESCE(error_message, %s),
                            updated_at = %s, lease_token = NULL, lease_expires_at = NULL
                        WHERE job_id = %s AND status = 'claimed' AND clip_id IS NULL
                        """,
                        (reason, now, jid),
                    )
                    cur = conn.execute(
                        """
                        UPDATE jobs
                        SET status = 'failed',
                            analysis_status = CASE WHEN analysis_status = 'running'
                                THEN 'failed' ELSE analysis_status END,
                            updated_at = %s
                        WHERE job_id = %s AND status = 'running' AND lease_token IS NULL
                        """,
                        (now, jid),
                    )
                    if blocks.rowcount or clips or queue_cur.rowcount or cur.rowcount:
                        self._settle_orphaned_billing(conn, jid, completed_charges)
                        reconciled.append(jid)
        return sorted(set(reconciled))

    def append_job_event(
        self, job_id: str, payload: dict[str, Any], *, event_type: str = "job_update"
    ) -> int | None:
        """Append and notify on commit, or return None if the job was deleted."""
        with self._connect() as conn:
            # Serialize allocation and commit per job so replay cannot skip an older ID.
            job = conn.execute(
                "SELECT job_id FROM jobs WHERE job_id = %s FOR NO KEY UPDATE", (job_id,)
            ).fetchone()
            if job is None:
                return None
            row = conn.execute(
                """
                INSERT INTO job_events (job_id, event_type, payload)
                VALUES (%s, %s, %s) RETURNING event_id
                """,
                (job_id, event_type, Jsonb(payload)),
            ).fetchone()
            assert row is not None
            event_id = row["event_id"]
            conn.execute("SELECT pg_notify(%s, %s)", (JOB_EVENTS_CHANNEL, f"{job_id}:{event_id}"))
            return event_id

    def list_job_events(self, job_id: str, after_event_id: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            return conn.execute(
                """
                SELECT event_id, event_type, payload FROM job_events
                WHERE job_id = %s AND event_id > %s ORDER BY event_id
                """,
                (job_id, after_event_id),
            ).fetchall()

    def get_latest_job_event_id(self, job_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT MAX(event_id) AS event_id FROM job_events WHERE job_id = %s", (job_id,)
            ).fetchone()
            assert row is not None
            return row["event_id"] or 0

    def enqueue_job(
        self,
        job_id: str,
        action: str = "run_all",
        *,
        preserve_job_status: bool = False,
    ) -> dict[str, Any]:
        """Enqueue a job action into `job_queue`, marking `jobs.status='queued'` unless preserved."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT job_id, status, source_type FROM jobs WHERE job_id = %s FOR UPDATE", (job_id,)
            ).fetchone()
            if row is None:
                raise JobRecordNotFoundError(f"Job not found: {job_id}")
            self.require_upload_ready(row, conn)
            return self._enqueue_in_tx(
                conn,
                job_id=job_id,
                action=action,
                preserve_job_status=preserve_job_status,
                now=_utc_now(),
            )

    def _enqueue_in_tx(
        self,
        conn: psycopg.Connection[dict[str, Any]],
        *,
        job_id: str,
        action: str,
        preserve_job_status: bool,
        now: str,
        clip_id: str | None = None,
        export_id: str | None = None,
    ) -> dict[str, Any]:
        """Enqueue using the caller's transaction and its lock on the parent job."""
        queue_id = f"q_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        is_clip_rerender = action.startswith("rerender_clip:")
        should_preserve = preserve_job_status or is_clip_rerender
        # Review confirmation may race the analysis worker marking its queue item complete.
        if is_clip_rerender or action == "resume_from_clip_fetcher":
            existing = conn.execute(
                """
                SELECT * FROM job_queue
                WHERE job_id = %s AND action = %s AND status = 'queued'
                  AND (clip_id IS NOT NULL) = %s
                ORDER BY created_at DESC LIMIT 1
                """,
                (job_id, action, clip_id is not None),
            ).fetchone()
        elif clip_id is None:
            existing = conn.execute(
                """
                SELECT * FROM job_queue
                WHERE job_id = %s AND status IN ('queued', 'claimed')
                ORDER BY created_at DESC LIMIT 1
                """,
                (job_id,),
            ).fetchone()
        else:
            existing = None
        if existing is not None:
            return dict(existing)

        conn.execute(
            """
            INSERT INTO job_queue (
                queue_id, job_id, action, status, worker_id,
                error_message, heartbeat_at, created_at, updated_at, clip_id, export_id
            )
            VALUES (%s, %s, %s, 'queued', NULL, NULL, %s, %s, %s, %s, %s)
            """,
            (queue_id, job_id, action, now, now, now, clip_id, export_id),
        )
        conn.execute("SELECT pg_notify(%s, %s)", (JOB_QUEUE_CHANNEL, job_id))
        if not should_preserve:
            conn.execute(
                "UPDATE jobs SET status = 'queued', updated_at = %s WHERE job_id = %s AND status != 'running'",
                (now, job_id),
            )
        row = conn.execute(
            "SELECT * FROM job_queue WHERE queue_id = %s",
            (queue_id,),
        ).fetchone()
        assert row is not None
        return dict(row)

    def enqueue_clip_rerender_atomic(
        self,
        job_id: str,
        clip_id: str,
        prepare_rerender: Callable[[dict[str, Any], dict[str, Any]], tuple[dict[str, Any], str]],
        price: Callable[[OutputResolution], int] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Commit the clip's rendering state and its queue item together."""
        with self._connect() as conn:
            job_row = conn.execute(
                "SELECT * FROM jobs WHERE job_id = %s FOR UPDATE", (job_id,)
            ).fetchone()
            if job_row is None:
                raise JobRecordNotFoundError(f"Job not found: {job_id}")
            if job_row["status"] == "cancelled" or (
                job_row["analysis_status"] != "completed"
                and job_row["status"] not in ("completed", "awaiting_selection")
            ):
                raise JobStateConflictError("Single-clip re-render requires completed source analysis")

            clip_row = conn.execute(
                "SELECT * FROM job_clips WHERE job_id = %s AND clip_id = %s FOR UPDATE",
                (job_id, clip_id),
            ).fetchone()
            if clip_row is None:
                raise ClipRecordNotFoundError(f"Clip '{clip_id}' has no persisted clip record")

            if clip_row["render_status"] not in ("draft", "ready", "failed", "rendering"):
                raise JobStateConflictError("Clip is unavailable for export")
            job_dict = dict(job_row)
            job_dict["job_config"] = _parse_job_config(
                job_dict.get("job_config"),
                min_sec=float(job_dict.get("min_clip_sec") or 30.0),
                max_sec=float(job_dict.get("max_clip_sec") or 75.0),
            )
            job_dict["telemetry"] = _parse_json_obj(job_dict.get("telemetry"), {})
            normalized_clip = self._attach_clip_exports(conn, [self._normalize_clip_row(clip_row)])[0]
            merged_overrides, start_block = prepare_rerender(job_dict, normalized_clip)
            if start_block not in ("clip_fetcher", "reframer", "renderer"):
                raise ValueError(f"Unsupported clip rerender start block: {start_block}")

            now = _utc_now()
            previous_overrides = normalized_clip["overrides"]
            revision_id = clip_row["revision_id"]
            if ClipOverrides.model_validate(merged_overrides) == ClipOverrides.model_validate(previous_overrides):
                merged_overrides = previous_overrides
            else:
                revision_id = uuid.uuid4().hex
            updated_clip = conn.execute(
                """
                UPDATE job_clips
                SET render_status = 'rendering', render_error = NULL,
                    overrides = %s::jsonb, revision_id = %s, updated_at = %s
                WHERE job_id = %s AND clip_id = %s RETURNING *
                """,
                (json.dumps(merged_overrides), revision_id, now, job_id, clip_id),
            ).fetchone()
            assert updated_clip is not None
            q_item = self._queue_clip_export_in_tx(
                conn, job_row, updated_clip, JobConfig.model_validate(job_dict["job_config"]),
                start_block, price, rerender=True, now=now,
            )
            conn.execute(
                """UPDATE jobs SET status = 'running', analysis_status = 'completed', updated_at = %s,
                       telemetry = telemetry - 'auto_export_paused_reason' WHERE job_id = %s""",
                (now, job_id),
            )
            return self._attach_clip_exports(conn, [self._normalize_clip_row(updated_clip)])[0], q_item

    def claim_next_queue_item(
        self,
        worker_id: str = "worker-main",
        *,
        lease_ttl_sec: int | None = None,
        queue_id: str | None = None,
        parent_lease: str | None = None,
    ) -> dict[str, Any] | None:
        """Claim an eligible item, using the parent lease only for job-wide work."""
        now = _utc_now()
        ttl = max(1, int(lease_ttl_sec if lease_ttl_sec is not None else self.default_lease_ttl_sec))
        token = str(uuid.uuid4())
        row_lock = "FOR UPDATE OF j" if queue_id is not None else "FOR UPDATE OF j SKIP LOCKED"
        no_conflicting_claim = """
            NOT EXISTS (
                SELECT 1 FROM job_queue AS held
                WHERE held.job_id = q.job_id AND held.status = 'claimed'
                  AND (q.clip_id IS NULL OR held.clip_id IS NULL OR held.clip_id = q.clip_id)
            )
        """
        with self._connect() as conn:
            candidate = conn.execute(
                f"""
                SELECT j.job_id, q.queue_id
                FROM jobs AS j JOIN job_queue AS q ON q.job_id = j.job_id
                WHERE q.status = 'queued' AND j.status <> 'cancelled'
                  AND (%s::text IS NULL OR q.queue_id = %s)
                  AND (
                      (%s::uuid IS NULL AND j.lease_token IS NULL)
                      OR (q.clip_id IS NOT NULL AND j.lease_token = %s::uuid
                          AND j.lease_expires_at > clock_timestamp())
                  )
                  AND {no_conflicting_claim}
                ORDER BY q.created_at ASC, q.queue_id ASC
                LIMIT 1 {row_lock}
                """,
                (queue_id, queue_id, parent_lease, parent_lease),
            ).fetchone()
            if candidate is None:
                return None
            job_id = candidate["job_id"]
            claimed = conn.execute(
                f"""
                UPDATE job_queue AS q
                SET status = 'claimed', worker_id = %s, heartbeat_at = %s, updated_at = %s,
                    lease_token = %s::uuid,
                    lease_expires_at = clock_timestamp() + make_interval(secs => %s)
                WHERE q.queue_id = %s AND q.status = 'queued' AND {no_conflicting_claim}
                RETURNING q.*
                """,
                (worker_id, now, now, token, ttl, candidate["queue_id"]),
            ).fetchone()
            if claimed is None:
                return None
            if claimed["clip_id"] is None:
                conn.execute(
                    "UPDATE jobs SET lease_token = %s, lease_expires_at = %s WHERE job_id = %s",
                    (claimed["lease_token"], claimed["lease_expires_at"], job_id),
                )
            else:
                conn.execute(
                    """UPDATE clip_exports SET status = 'exporting', started_at = clock_timestamp(),
                           updated_at = clock_timestamp() WHERE export_id = %s""",
                    (claimed["export_id"],),
                )
            return {**claimed, "lease_token": token,
                    "lease_expires_at": claimed["lease_expires_at"].isoformat()}

    @staticmethod
    def _verify_queue_lease_in_tx(conn: Connection, queue_id: str, token: str) -> bool:
        return conn.execute(
            """SELECT 1 FROM job_queue q JOIN jobs j ON j.job_id = q.job_id
               WHERE q.queue_id = %s AND q.status = 'claimed' AND q.lease_token = %s::uuid
                 AND q.lease_expires_at > clock_timestamp() AND j.status <> 'cancelled'""",
            (queue_id, token),
        ).fetchone() is not None

    def verify_queue_lease(self, queue_id: str, token: str) -> bool:
        with self._connect() as conn:
            return self._verify_queue_lease_in_tx(conn, queue_id, token)

    def renew_clip_lease(self, queue_id: str, token: str, ttl: int) -> bool:
        with self._connect() as conn:
            return conn.execute(
                """UPDATE job_queue SET lease_expires_at = clock_timestamp() + make_interval(secs => %s),
                       heartbeat_at = %s, updated_at = %s
                   WHERE queue_id = %s AND clip_id IS NOT NULL AND status = 'claimed'
                     AND lease_token = %s::uuid AND lease_expires_at > clock_timestamp()""",
                (ttl, _utc_now(), _utc_now(), queue_id, token),
            ).rowcount == 1

    @contextmanager
    def manifest_lock(
        self, job_id: str, queue_id: str, token: str
    ) -> Iterator[tuple[Connection, dict[str, Any]]]:
        """Serialize a manifest merge and receipt update with claims, cancellation, and recovery."""
        with self.locked_job(job_id) as (conn, job):
            if not self._verify_queue_lease_in_tx(conn, queue_id, token):
                raise JobLeaseLostError(f"Lost active export lease for queue item '{queue_id}'")
            yield conn, job

    def get_export_inputs(self, export_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT e.*, r.overrides FROM clip_exports e JOIN clip_revisions r USING (revision_id)
                   WHERE e.export_id = %s""",
                (export_id,),
            ).fetchone()
            if row is None:
                raise ClipRecordNotFoundError(f"Export '{export_id}' has no frozen revision")
            return row

    def finish_clip_export_in_tx(
        self, conn: Connection, job: dict[str, Any], item: dict[str, Any],
        *, output: dict[str, Any] | None = None, error: str | None = None,
        error_code: str | None = None, cancelled: bool = False,
    ) -> None:
        """Commit one terminal receipt, its clip state, and its billing outcome."""
        queue_id, clip_id, job_id = item["queue_id"], item["clip_id"], job["job_id"]
        status = "exported" if output is not None else ("cancelled" if cancelled else "failed")
        media = output or {}
        receipt = conn.execute(
            """
            UPDATE clip_exports SET status = %s, error_message = %s, error_code = %s,
                video_key = %s, subtitle_key = %s, poster_key = %s, file_size_bytes = %s, duration_sec = %s,
                updated_at = clock_timestamp(), completed_at = clock_timestamp()
            WHERE export_id = %s AND queue_id = %s AND status IN ('queued', 'exporting')
            RETURNING revision_id, billing_key
            """,
            (status, error, error_code, media.get("video_key"), media.get("subtitle_key"),
             media.get("poster_key"), media.get("file_size_bytes"), media.get("duration_sec"),
             item["export_id"], queue_id),
        ).fetchone()
        if receipt is None:
            return
        now = _utc_now()
        conn.execute(
            """UPDATE job_queue SET status = %s, error_message = %s, updated_at = %s,
                   lease_token = NULL, lease_expires_at = NULL WHERE queue_id = %s""",
            ("completed" if output is not None else status, error, now, queue_id),
        )
        pending = conn.execute(
            """SELECT 1 FROM job_queue WHERE job_id = %s AND clip_id = %s
               AND status = 'queued' LIMIT 1""",
            (job_id, clip_id),
        ).fetchone() is not None
        conn.execute(
            """UPDATE job_clips SET render_status = %s, render_error = %s, updated_at = %s
               WHERE job_id = %s AND clip_id = %s""",
            ("rendering" if pending else ("ready" if output is not None else status),
             None if pending else error, now, job_id, clip_id),
        )
        if output is not None:
            conn.execute(
                """UPDATE job_clips SET video_key = %s, subtitle_key = %s, poster_key = %s,
                       file_size_bytes = %s, duration_sec = %s, exported_revision_id = %s
                   WHERE job_id = %s AND clip_id = %s""",
                (output["video_key"], output["subtitle_key"], output["poster_key"],
                 output["file_size_bytes"], output["duration_sec"], receipt["revision_id"],
                 job_id, clip_id),
            )
        self._settle_billing_in_tx(
            conn, job, scopes={queue_id},
            completed={receipt["billing_key"]} if output is not None else set(),
        )
        conn.execute(
            """UPDATE jobs SET status = 'completed', updated_at = %s
               WHERE job_id = %s AND status <> 'cancelled' AND NOT EXISTS (
                   SELECT 1 FROM clip_exports WHERE job_id = %s AND status IN ('queued', 'exporting')
               )""",
            (now, job_id, job_id),
        )
        conn.execute("SELECT pg_notify(%s, %s)", (JOB_QUEUE_CHANNEL, job_id))

    def complete_queue_item(
        self,
        queue_id: str,
        *,
        status: str = "completed",
        error_message: str | None = None,
        lease_token: str | None = None,
        release_lease: bool = True,
    ) -> bool:
        """Update queue item status, optionally fenced by `lease_token` and atomically releasing the lease."""
        now = _utc_now()
        clean_token = _parse_uuid_str(lease_token) if lease_token is not None else None
        if lease_token is not None and clean_token is None:
            return False
        with self._connect() as conn:
            q_row = conn.execute(
                "SELECT * FROM job_queue WHERE queue_id = %s",
                (queue_id,),
            ).fetchone()
            if q_row is None:
                return False
            job_id = q_row["job_id"]
            job_row = conn.execute(
                "SELECT * FROM jobs WHERE job_id = %s FOR UPDATE",
                (job_id,),
            ).fetchone()
            if job_row is None:
                return False
            if q_row["clip_id"] is not None:
                if clean_token is not None and not self._verify_queue_lease_in_tx(conn, queue_id, clean_token):
                    return False
                if status == "claimed":
                    return False
                self.finish_clip_export_in_tx(
                    conn, job_row, q_row, error=error_message or "Export ended before publication",
                    cancelled=status == "cancelled",
                )
                return True
            if clean_token is not None:
                if not self._verify_queue_lease_in_tx(conn, queue_id, clean_token):
                    return False
                current_token = str(job_row["lease_token"]) if job_row["lease_token"] is not None else None
                if current_token != clean_token:
                    return False

            cur = conn.execute(
                """
                UPDATE job_queue
                SET status = %s, error_message = %s, heartbeat_at = %s, updated_at = %s,
                    lease_token = CASE WHEN %s THEN NULL ELSE lease_token END,
                    lease_expires_at = CASE WHEN %s THEN NULL ELSE lease_expires_at END
                WHERE queue_id = %s
                """,
                (status, error_message, now, now, status != "claimed", status != "claimed", queue_id),
            )
            if release_lease and status != "claimed":
                if clean_token is not None:
                    conn.execute(
                        """
                        UPDATE jobs
                        SET lease_token = NULL, lease_expires_at = NULL
                        WHERE job_id = %s AND lease_token = %s::uuid
                        """,
                        (job_id, clean_token),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE jobs
                        SET lease_token = NULL, lease_expires_at = NULL
                        WHERE job_id = %s
                        """,
                        (job_id,),
                    )
            return (cur.rowcount or 0) > 0

    def cancel_job(
        self, job_id: str, *, completed_charges: Callable[[str], set[str]] | None = None
    ) -> dict[str, Any] | None:
        """Mark a job, its queued/claimed items, and any running block as `cancelled` and clear any lease."""
        now = _utc_now()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE job_id = %s FOR UPDATE", (job_id,)
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE job_clips SET render_status = 'cancelled', render_error = NULL, updated_at = %s
                WHERE job_id = %s AND render_status = 'rendering'
                """,
                (now, job_id),
            )
            conn.execute(
                """
                UPDATE job_queue
                SET status = 'cancelled', updated_at = %s, lease_token = NULL, lease_expires_at = NULL
                WHERE job_id = %s AND status IN ('queued', 'claimed')
                """,
                (now, job_id),
            )
            cancelled_exports = conn.execute(
                """UPDATE clip_exports SET status = 'cancelled', completed_at = clock_timestamp(),
                       updated_at = clock_timestamp() WHERE job_id = %s AND status IN ('queued', 'exporting')
                   RETURNING queue_id""",
                (job_id,),
            ).fetchall()
            self._settle_billing_in_tx(conn, row, scopes={e["queue_id"] for e in cancelled_exports})
            conn.execute(
                """
                UPDATE job_blocks
                SET status = 'cancelled', error_message = 'Cancelled by user', updated_at = %s
                WHERE job_id = %s AND status = 'running'
                """,
                (now, job_id),
            )
            conn.execute(
                """
                UPDATE jobs
                SET status = 'cancelled',
                    analysis_status = CASE WHEN analysis_status = 'completed' THEN 'completed' ELSE 'cancelled' END,
                    lease_token = NULL,
                    lease_expires_at = NULL,
                    updated_at = %s
                WHERE job_id = %s
                """,
                (now, job_id),
            )
            if self.billing is not None and row["billing_pending"]:
                completed = completed_charges(job_id) if completed_charges else set()
                self._settle_billing_in_tx(
                    conn, row, scopes=set(row["billing_pending"].values()), completed=completed
                )
        return self.get_job(job_id)

    def count_queue_metrics(self) -> dict[str, int]:
        """Return counts of `queued` and `claimed` (active) queue items."""
        with self._connect() as conn:
            queued_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM job_queue WHERE status = 'queued'"
            ).fetchone()
            claimed_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM job_queue WHERE status = 'claimed'"
            ).fetchone()
            q_cnt = int(queued_row["cnt"]) if queued_row else 0
            c_cnt = int(claimed_row["cnt"]) if claimed_row else 0
            return {"queued_jobs": q_cnt, "active_jobs": c_cnt}

    def get_queue_position(self, job_id: str) -> int | None:
        """Return 1-based queue position for a `queued` job, or None if not queued."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT job_id FROM job_queue WHERE status = 'queued' ORDER BY created_at ASC"
            ).fetchall()
            for idx, r in enumerate(rows, start=1):
                if r["job_id"] == job_id:
                    return idx
            return None

    def _hydrate_job(
        self,
        conn: psycopg.Connection[dict[str, Any]],
        row: dict[str, Any],
    ) -> dict[str, Any]:
        job_dict = dict(row)
        job_dict.pop("r2_put_expires_at", None)
        job_dict.pop("r2_legacy_put_targets", None)
        if job_dict.get("lease_token") is not None:
            job_dict["lease_token"] = str(job_dict["lease_token"])
        if isinstance(job_dict.get("lease_expires_at"), datetime):
            job_dict["lease_expires_at"] = job_dict["lease_expires_at"].isoformat()
        job_id = job_dict["job_id"]
        block_rows = conn.execute(
            "SELECT * FROM job_blocks WHERE job_id = %s", (job_id,)
        ).fetchall()
        by_name = {b["block_name"]: dict(b) for b in block_rows}
        ordered_blocks = [
            by_name[name] for name in BLOCK_ORDER if name in by_name
        ]
        job_dict["blocks"] = ordered_blocks
        job_dict["job_config"] = _parse_job_config(
            job_dict.get("job_config"),
            min_sec=float(job_dict.get("min_clip_sec") or 30.0),
            max_sec=float(job_dict.get("max_clip_sec") or 75.0),
        )
        job_dict["telemetry"] = _parse_json_obj(job_dict.get("telemetry"), {})

        clip_rows = conn.execute(
            "SELECT * FROM job_clips WHERE job_id = %s ORDER BY clip_id ASC",
            (job_id,),
        ).fetchall()
        job_dict["clips"] = self._attach_clip_exports(
            conn, [self._normalize_clip_row(dict(c)) for c in clip_rows]
        )
        return job_dict
