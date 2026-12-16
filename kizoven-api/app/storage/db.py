"""Pure PostgreSQL persistence layer with connection pooling, `job_clips` fast history, and `FOR UPDATE SKIP LOCKED` queue."""

from __future__ import annotations

import json
import queue
import threading
import uuid
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator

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


class ClipRecordNotFoundError(KeyError):
    """The clip has no persisted row."""


class JobActiveError(RuntimeError):
    """The job has active work and cannot be deleted."""


class JobStateConflictError(RuntimeError):
    """The job status prevents the requested operation."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _utc_after_hours(hours: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=max(1, int(hours)))).isoformat()


def _parse_job_config(
    raw: Any, min_sec: float = 30.0, max_sec: float = 75.0
) -> dict[str, Any]:
    if isinstance(raw, dict):
        data = dict(raw)
    elif isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
        except Exception:
            data = {}
    else:
        data = {}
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
                with conn:
                    yield conn
            return

        self._slots.acquire()
        conn: psycopg.Connection[dict[str, Any]] | None = None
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

            with conn:
                yield conn

            if not self._closed and self._is_usable(conn):
                self._idle.put(conn)
            else:
                try:
                    conn.close()
                except Exception:
                    pass
        except Exception:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            raise
        finally:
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
    ) -> None:
        resolved = str(database_url or "").strip() or DEFAULT_POSTGRES_URL
        if not resolved.startswith(("postgresql://", "postgres://")):
            raise ValueError(
                f"JobRepository requires a PostgreSQL connection URL (got '{resolved}')"
            )
        self.database_url = resolved
        self.pool_min = max(1, int(pool_min))
        self.pool_max = max(self.pool_min, int(pool_max))
        self._pool = _PostgresConnectionPool(
            self.database_url, min_size=self.pool_min, max_size=self.pool_max
        )
        self.billing: BillingStore | None = None
        self.init_db()

    def close(self) -> None:
        """Close all pooled PostgreSQL connections."""
        self._pool.close()

    @contextmanager
    def _connect(self) -> Iterator[psycopg.Connection[dict[str, Any]]]:
        with self._pool.connection() as conn:
            yield conn

    def init_db(self) -> None:
        """Create `jobs`, `job_blocks`, `job_queue`, `job_clips` tables and indexes if they do not exist."""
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
            # 5 Required PostgreSQL indexes for fast SaaS history & queue polling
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
                "ALTER TABLE job_queue ADD COLUMN IF NOT EXISTS render_resolution TEXT"
            )
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS billing_pending JSONB NOT NULL DEFAULT '{}'::jsonb"
            )

            conn.execute("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS r2_put_expires_at TIMESTAMPTZ")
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
    def record_put_grant(conn: Connection, job_id: str, expires_sec: int) -> None:
        conn.execute(
            """
            UPDATE jobs SET r2_put_expires_at = GREATEST(
                r2_put_expires_at, clock_timestamp() + %s * INTERVAL '1 second'
            ) WHERE job_id = %s
            """,
            (expires_sec, job_id),
        )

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
                AND worker_id = %s AND heartbeat_at = %s
            """,
            (item["job_id"], item["queue_id"], item["worker_id"], item["heartbeat_at"]),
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
                SELECT 1 FROM job_queue WHERE job_id = %(id)s AND status IN ('queued', 'claimed')
                UNION ALL SELECT 1 FROM job_blocks WHERE job_id = %(id)s AND status = 'running'
                UNION ALL SELECT 1 FROM job_clips WHERE job_id = %(id)s AND render_status = 'rendering'
                UNION ALL SELECT 1 FROM job_erasure_guards WHERE job_id = %(id)s
                    AND (publication_pending OR provider_deadline IS NULL OR provider_deadline > clock_timestamp())
                LIMIT 1
                """,
                {"id": job_id},
            ).fetchone() is not None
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

    def select_clips_for_render(
        self, job_id: str, clip_ids: list[str], price: Callable[[JobConfig], int], *, enqueue: bool
    ) -> dict[str, Any]:
        """Commit selection, charges, and the render start together under the job lock."""
        with self._connect() as conn:
            job = self._lock_job(conn, job_id)
            if job["status"] != "awaiting_selection" and not (
                job["status"] == "failed" and conn.execute(
                    "SELECT 1 FROM job_blocks WHERE job_id = %s AND block_name = 'curator' AND status = 'completed'",
                    (job_id,),
                ).fetchone()
            ):
                raise JobStateConflictError("Job is not awaiting clip selection")
            cfg = JobConfig.model_validate(_parse_job_config(job["job_config"]))
            cfg.selected_clip_ids = clip_ids
            self._charge_render_in_tx(
                conn, job, dict.fromkeys(clip_ids, "render"), price(cfg), attempt=uuid.uuid4().hex
            )
            now = _utc_now()
            conn.execute(
                "UPDATE jobs SET job_config = %s, status = %s, updated_at = %s WHERE job_id = %s",
                (Jsonb(cfg.model_dump()), "queued" if enqueue else "running", now, job_id),
            )
            if enqueue:
                self._enqueue_in_tx(
                    conn, job_id=job_id, action="resume_from_clip_fetcher",
                    preserve_job_status=True, now=now,
                )
        updated = self.get_job(job_id)
        assert updated is not None
        return updated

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
            "SELECT queue_id, action FROM job_queue WHERE job_id = %s AND status = 'queued'", (job_id,)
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
        conn: Connection | None = None,
    ) -> dict[str, Any]:
        """Insert a new job with `job_config` JSONB, `expires_at`, and 6 pending block rows."""
        validate_job_id(job_id)
        now = _utc_now()
        resolved_expires_at = expires_at or _utc_after_hours(retention_hours)
        if isinstance(job_config, JobConfig):
            cfg_dict = job_config.model_dump()
        elif isinstance(job_config, dict):
            merged = dict(job_config)
            merged.setdefault("min_clip_sec", min_clip_sec)
            merged.setdefault("max_clip_sec", max_clip_sec)
            cfg_dict = JobConfig.model_validate(merged).model_dump()
        else:
            cfg_dict = JobConfig(
                min_clip_sec=min_clip_sec, max_clip_sec=max_clip_sec
            ).model_dump()

        eff_min = float(cfg_dict["min_clip_sec"])
        eff_max = float(cfg_dict["max_clip_sec"])
        cfg_json = json.dumps(cfg_dict)

        with (self._connect() if conn is None else nullcontext(conn)) as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, user_id, source_type, source_uri, title,
                    min_clip_sec, max_clip_sec, job_config, telemetry, status,
                    expires_at, created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, '{}'::jsonb, 'created', %s, %s, %s)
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
                    "SELECT * FROM jobs WHERE user_id = %s ORDER BY created_at DESC",
                    (user_id.strip(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM jobs ORDER BY created_at DESC"
                ).fetchall()
            return [self._hydrate_job(conn, row) for row in rows]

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
        conn: Connection | None = None,
    ) -> dict[str, Any] | None:
        """Return the newest active job matching `source_uri` (scoped to `user_id` or anonymous)."""
        clean_uri = (source_uri or "").strip()
        if not clean_uri:
            return None
        target = normalizer(clean_uri) if normalizer else clean_uri
        clean_uid = (user_id or "").strip() or None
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
                if row_norm == target:
                    return self._hydrate_job(conn, row)
            return None

    def update_job_config(
        self, job_id: str, job_config: JobConfig | dict[str, Any]
    ) -> dict[str, Any] | None:
        """Update `job_config` JSONB on an existing job."""
        now = _utc_now()
        cfg_obj = (
            job_config
            if isinstance(job_config, JobConfig)
            else JobConfig.model_validate(job_config)
        )
        cfg_dict = cfg_obj.model_dump()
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
        d.setdefault("poster_key", None)
        return d

    def save_job_clips(
        self,
        job_id: str,
        user_id: str | None,
        clips: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Persist fast-history summary rows in `job_clips` for `job_id`."""
        now = _utc_now()
        with self._connect() as conn:
            conn.execute("SELECT job_id FROM jobs WHERE job_id = %s FOR UPDATE", (job_id,))
            conn.execute("DELETE FROM job_clips WHERE job_id = %s", (job_id,))
            for clip in clips:
                hashtags = clip.get("hashtags") or []
                overrides = clip.get("overrides") or {}
                created_at = str(clip.get("created_at") or now)
                updated_at = str(clip.get("updated_at") or now)
                conn.execute(
                    """
                    INSERT INTO job_clips (
                        clip_id, job_id, user_id, title, hook, reason, virality_score,
                        is_heatmap_peak, duration_sec, video_key, subtitle_key, poster_key,
                        social_caption, hashtags, file_size_bytes, overrides,
                        render_status, render_error, created_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s, %s, %s, %s)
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
                        created_at,
                        updated_at,
                    ),
                )
        return self.list_job_clips(job_id=job_id)

    def get_job_clip(self, job_id: str, clip_id: str) -> dict[str, Any] | None:
        """Fetch a single clip summary row from `job_clips`."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM job_clips WHERE job_id = %s AND clip_id = %s",
                (job_id, clip_id),
            ).fetchone()
            return self._normalize_clip_row(dict(row)) if row is not None else None

    @staticmethod
    def _has_queued_clip_rerender(
        conn: psycopg.Connection[dict[str, Any]], job_id: str, clip_id: str
    ) -> bool:
        return conn.execute(
            """
            SELECT 1 FROM job_queue
            WHERE job_id = %s AND status = 'queued' AND starts_with(action, %s)
            LIMIT 1
            """,
            (job_id, f"rerender_clip:{clip_id}:"),
        ).fetchone() is not None

    def upsert_job_clip(
        self,
        job_id: str,
        user_id: str | None,
        clip: dict[str, Any],
        *,
        preserve_rendering_if_queued: bool = False,
    ) -> dict[str, Any]:
        """Insert or update a single clip row in `job_clips` without deleting sibling clips."""
        now = _utc_now()
        clip_id = str(clip["clip_id"])
        hashtags = clip.get("hashtags") or []
        has_explicit_overrides = "overrides" in clip and clip["overrides"] is not None
        update_overrides = "overrides = EXCLUDED.overrides," if has_explicit_overrides else ""
        render_status = str(clip.get("render_status") or "ready")
        render_error = clip.get("render_error")
        created_at = str(clip.get("created_at") or now)
        updated_at = str(clip.get("updated_at") or now)
        with self._connect() as conn:
            conn.execute("SELECT job_id FROM jobs WHERE job_id = %s FOR UPDATE", (job_id,))
            if preserve_rendering_if_queued and self._has_queued_clip_rerender(conn, job_id, clip_id):
                render_status, render_error = "rendering", None
            conn.execute(
                f"""
                INSERT INTO job_clips (
                    clip_id, job_id, user_id, title, hook, reason, virality_score,
                    is_heatmap_peak, duration_sec, video_key, subtitle_key, poster_key,
                    social_caption, hashtags, file_size_bytes, overrides,
                    render_status, render_error, created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s, %s, %s, %s)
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
                        updated_at = %s
                    WHERE job_id = %s AND clip_id = %s
                    """,
                    (render_status, render_error, json.dumps(overrides), now, job_id, clip_id),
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
        *, user_id: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Merge overrides under the clip lock, leaving render state to the worker."""
        with self.locked_job(job_id, user_id=user_id) as (conn, _job):
            row = conn.execute(
                "SELECT * FROM job_clips WHERE job_id = %s AND clip_id = %s FOR UPDATE",
                (job_id, clip_id),
            ).fetchone()
            if row is None:
                raise ClipRecordNotFoundError(f"Clip '{clip_id}' has no persisted clip record")
            normalized = self._normalize_clip_row(dict(row))
            prev_overrides = dict(normalized.get("overrides") or {})
            merged_overrides = merge_and_validate(normalized)
            updated = conn.execute(
                """
                UPDATE job_clips SET overrides = %s::jsonb, updated_at = %s
                WHERE job_id = %s AND clip_id = %s RETURNING *
                """,
                (json.dumps(merged_overrides), _utc_now(), job_id, clip_id),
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
                    "SELECT * FROM job_clips WHERE user_id = %s ORDER BY created_at DESC",
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM job_clips ORDER BY created_at DESC"
                ).fetchall()
            return [self._normalize_clip_row(dict(r)) for r in rows]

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
                  WHERE jq.job_id = jc.job_id AND jq.status = 'queued'
                    AND starts_with(jq.action, 'rerender_clip:' || jc.clip_id || ':')
              )
            RETURNING jc.job_id
            """,
            (reason, now, job_ids),
        ).fetchall()
        return {row["job_id"] for row in rows}

    def recover_orphaned_jobs(
        self, reason: str = "Interrupted by server restart",
        *, completed_charges: Callable[[str], set[str]] | None = None,
    ) -> int:
        """Reset any orphaned `running` jobs, blocks, and claimed queue items on startup."""
        now = _utc_now()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT job_id FROM jobs
                WHERE status = 'running'
                   OR job_id IN (SELECT job_id FROM job_blocks WHERE status = 'running')
                   OR job_id IN (SELECT job_id FROM job_clips WHERE render_status = 'rendering')
                   OR job_id IN (SELECT job_id FROM job_queue WHERE status = 'claimed')
                ORDER BY job_id FOR UPDATE
                """
            ).fetchall()
            job_ids = [row["job_id"] for row in rows]
            if not job_ids:
                return 0
            conn.execute(
                """
                UPDATE job_blocks
                SET status = 'failed',
                    error_message = COALESCE(error_message, %s),
                    updated_at = %s
                WHERE status = 'running' AND job_id = ANY(%s)
                """,
                (reason, now, job_ids),
            )
            recovered = self._fail_orphaned_clip_renders(conn, job_ids, reason, now)
            queue_rows = conn.execute(
                """
                UPDATE job_queue
                SET status = 'failed',
                    error_message = COALESCE(error_message, %s),
                    updated_at = %s
                WHERE status = 'claimed' AND job_id = ANY(%s)
                RETURNING job_id
                """,
                (reason, now, job_ids),
            ).fetchall()
            job_rows = conn.execute(
                """
                UPDATE jobs
                SET status = 'failed',
                    updated_at = %s
                WHERE status = 'running' AND job_id = ANY(%s)
                RETURNING job_id
                """,
                (now, job_ids),
            ).fetchall()
            recovered.update(row["job_id"] for row in queue_rows)
            recovered.update(row["job_id"] for row in job_rows)
            for job_id in job_ids:
                self._settle_orphaned_billing(conn, job_id, completed_charges)
            return len(recovered)

    def reconcile_stale_jobs(
        self,
        *,
        stale_after_sec: int,
        exclude_job_ids: set[str] | frozenset[str] = frozenset(),
        is_live: Callable[[str], bool] | None = None,
        reason: str = "Interrupted: stale running job reconciled",
        completed_charges: Callable[[str], set[str]] | None = None,
    ) -> list[str]:
        """Fail orphaned `running` jobs/blocks and `claimed` queue items older than `stale_after_sec`."""
        now = _utc_now()
        cutoff = (
            datetime.now(timezone.utc) - timedelta(seconds=max(1, int(stale_after_sec)))
        ).isoformat()
        excluded = set(exclude_job_ids)
        reconciled: list[str] = []
        with self._connect() as conn:
            candidates = conn.execute(
                """
                SELECT job_id FROM jobs WHERE status = 'running' AND updated_at < %s
                UNION
                SELECT job_id FROM job_queue WHERE status = 'claimed' AND updated_at < %s
                UNION
                SELECT job_id FROM job_clips
                WHERE render_status = 'rendering' AND COALESCE(updated_at, created_at) < %s
                """,
                (cutoff, cutoff, cutoff),
            ).fetchall()
            candidate_ids = {row["job_id"] for row in candidates}
            for jid in sorted(candidate_ids):
                if jid in excluded:
                    continue
                row = conn.execute(
                    "SELECT job_id FROM jobs WHERE job_id = %s FOR UPDATE", (jid,)
                ).fetchone()
                if row is None or (is_live is not None and is_live(jid)):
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
                queue = conn.execute(
                    """
                    UPDATE job_queue
                    SET status = 'failed',
                        error_message = COALESCE(error_message, %s),
                        updated_at = %s
                    WHERE job_id = %s AND status = 'claimed'
                    """,
                    (reason, now, jid),
                )
                cur = conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'failed',
                        updated_at = %s
                    WHERE job_id = %s AND status = 'running'
                    """,
                    (now, jid),
                )
                if blocks.rowcount or clips or queue.rowcount or cur.rowcount:
                    self._settle_orphaned_billing(conn, jid, completed_charges)
                    reconciled.append(jid)
        return reconciled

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
                "SELECT job_id, status FROM jobs WHERE job_id = %s FOR UPDATE", (job_id,)
            ).fetchone()
            if row is None:
                raise JobRecordNotFoundError(f"Job not found: {job_id}")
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
                ORDER BY created_at DESC LIMIT 1
                """,
                (job_id, action),
            ).fetchone()
        else:
            existing = conn.execute(
                """
                SELECT * FROM job_queue
                WHERE job_id = %s AND status IN ('queued', 'claimed')
                ORDER BY created_at DESC LIMIT 1
                """,
                (job_id,),
            ).fetchone()
        if existing is not None:
            return dict(existing)

        conn.execute(
            """
            INSERT INTO job_queue (
                queue_id, job_id, action, status, worker_id,
                error_message, heartbeat_at, created_at, updated_at
            )
            VALUES (%s, %s, %s, 'queued', NULL, NULL, %s, %s, %s)
            """,
            (queue_id, job_id, action, now, now, now),
        )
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
            if job_row.get("status") != "completed":
                raise JobStateConflictError("Single-clip re-render requires the parent job to be completed")

            clip_row = conn.execute(
                "SELECT * FROM job_clips WHERE job_id = %s AND clip_id = %s FOR UPDATE",
                (job_id, clip_id),
            ).fetchone()
            if clip_row is None:
                raise ClipRecordNotFoundError(f"Clip '{clip_id}' has no persisted clip record")

            job_dict = dict(job_row)
            job_dict["job_config"] = _parse_job_config(
                job_dict.get("job_config"),
                min_sec=float(job_dict.get("min_clip_sec") or 30.0),
                max_sec=float(job_dict.get("max_clip_sec") or 75.0),
            )
            job_dict["telemetry"] = _parse_json_obj(job_dict.get("telemetry"), {})
            normalized_clip = self._normalize_clip_row(dict(clip_row))
            merged_overrides, start_block = prepare_rerender(job_dict, normalized_clip)
            if start_block not in ("clip_fetcher", "reframer", "renderer"):
                raise ValueError(f"Unsupported clip rerender start block: {start_block}")

            now = _utc_now()
            updated_clip = conn.execute(
                """
                UPDATE job_clips
                SET render_status = 'rendering', render_error = NULL, overrides = %s::jsonb, updated_at = %s
                WHERE job_id = %s AND clip_id = %s RETURNING *
                """,
                (json.dumps(merged_overrides), now, job_id, clip_id),
            ).fetchone()
            assert updated_clip is not None
            q_item = self._enqueue_in_tx(
                conn,
                job_id=job_id,
                action=f"rerender_clip:{clip_id}:{start_block}",
                preserve_job_status=True,
                now=now,
            )
            if price is not None and self.billing is not None and job_row["user_id"]:
                resolution = (
                    ClipOverrides.model_validate(merged_overrides).output_resolution
                    or JobConfig.model_validate(job_dict["job_config"]).output_resolution
                )
                queue_id = q_item["queue_id"]
                if q_item["render_resolution"] != resolution:
                    self._settle_billing_in_tx(conn, job_row, scopes={queue_id})
                    self._charge_render_in_tx(
                        conn, job_row, {clip_id: queue_id}, price(resolution),
                        attempt=uuid.uuid4().hex, reason="rerender",
                    )
                    conn.execute(
                        "UPDATE job_queue SET render_resolution = %s WHERE queue_id = %s",
                        (resolution, queue_id),
                    )
                    q_item["render_resolution"] = resolution
            return self._normalize_clip_row(dict(updated_clip)), q_item

    def claim_next_queue_item(
        self, worker_id: str = "worker-main"
    ) -> dict[str, Any] | None:
        """Atomically claim the oldest `queued` item using PostgreSQL `FOR UPDATE SKIP LOCKED`."""
        now = _utc_now()
        with self._connect() as conn:
            row = conn.execute(
                """
                WITH candidate AS (
                    SELECT q.queue_id
                    FROM job_queue q
                    JOIN jobs j ON j.job_id = q.job_id
                    WHERE q.status = 'queued'
                      AND NOT EXISTS (
                          SELECT 1 FROM job_queue q2
                          WHERE q2.job_id = q.job_id AND q2.status = 'claimed'
                      )
                    ORDER BY q.created_at ASC, q.queue_id ASC
                    FOR UPDATE OF j SKIP LOCKED
                    LIMIT 1
                )
                UPDATE job_queue
                SET status = 'claimed',
                    worker_id = %s,
                    heartbeat_at = %s,
                    updated_at = %s
                FROM candidate
                WHERE job_queue.queue_id = candidate.queue_id
                RETURNING job_queue.*
                """,
                (worker_id, now, now),
            ).fetchone()
            return dict(row) if row is not None else None

    def complete_queue_item(
        self,
        queue_id: str,
        *,
        status: str = "completed",
        error_message: str | None = None,
    ) -> None:
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE job_queue
                SET status = %s, error_message = %s, heartbeat_at = %s, updated_at = %s
                WHERE queue_id = %s
                """,
                (status, error_message, now, now, queue_id),
            )

    def cancel_job(
        self, job_id: str, *, completed_charges: Callable[[str], set[str]] | None = None
    ) -> dict[str, Any] | None:
        """Mark a job, its queued/claimed items, and any running block as `cancelled`."""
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
                SET status = 'cancelled', updated_at = %s
                WHERE job_id = %s AND status IN ('queued', 'claimed')
                """,
                (now, job_id),
            )
            conn.execute(
                """
                UPDATE job_blocks
                SET status = 'cancelled', error_message = 'Cancelled by user', updated_at = %s
                WHERE job_id = %s AND status = 'running'
                """,
                (now, job_id),
            )
            conn.execute(
                "UPDATE jobs SET status = 'cancelled', updated_at = %s WHERE job_id = %s",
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
        job_dict["clips"] = [self._normalize_clip_row(dict(c)) for c in clip_rows]
        return job_dict
