"""Hybrid Control-Plane JobRunner: transactional queue, SSE pub/sub, Review Mode, and zero-disk R2/E2B routing."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import threading
import time
from contextlib import asynccontextmanager, contextmanager, suppress
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Iterator

from app.tools.clipper.blocks.base import BlockContext, BlockRegistry, MissingPrerequisiteError
from app.tools.clipper.blocks.ingestor import JobCancelledError as IngestCancelledError
from app.tools.clipper.compute.adapter import (
    ComputeAdapter,
    E2BSandboxComputeAdapter,
    LocalComputeAdapter,
    SANDBOX_APP_DIR,
    SANDBOX_MEDIA_BATCH_BLOCKS,
    _parse_worker_result,
    drain_on_cancel,
)
from app.platform.config import Settings
from app.tools.clipper.contracts.errors import classify_error, enrich_error_fields
from app.tools.clipper.contracts.schemas import (
    BLOCK_ORDER,
    ClipOverrides,
    ClipsPlanArtifact,
    CropPlanArtifact,
    JobConfig,
    MetaArtifact,
    OutputResolution,
    RawClipsArtifact,
    RenderManifestArtifact,
    TranscriptArtifact,
    apply_clip_trim_overrides,
    total_spans_duration,
)
from app.platform.storage.workspace import JobWorkspace, extract_upload_filename
from app.platform.storage.adapter import (
    LocalStorageAdapter,
    R2StorageAdapter,
    StorageAdapter,
    build_attempt_rel_path,
    build_object_key,
    create_storage_adapter,
)
# The sandbox entry point runs on the existing media-only image.
if __name__ != "__main__":
    from app.platform.billing.errors import InsufficientCreditsError
    from app.tools.clipper.pricing import analysis_cost, render_cost, rerender_cost
    from app.platform.billing.store import BillingStore, Connection
    from app.tools.clipper.db import (
        JobLeaseLostError,
        JobRecordNotFoundError,
        JobRepository,
        JobStateConflictError,
    )


EXPORT_MANIFESTS = {
    "clip_fetcher": ("04_clips_raw.json", "clips", RawClipsArtifact),
    "reframer": ("04_crop_plan.json", "plans", CropPlanArtifact),
    "renderer": ("06_render_manifest.json", "outputs", RenderManifestArtifact),
}
logger = logging.getLogger(__name__)


class AttemptStorage:
    """Route writes to attempt staging and read unchanged prerequisites from the parent job."""

    def __init__(self, storage: StorageAdapter, token: str, *, analysis: bool = False) -> None:
        self.storage = storage
        self.token = token
        self.backend_name = storage.backend_name
        self.analysis = analysis
        self.staged_files: set[str] = set()

    def can_stage(self, rel: str) -> bool:
        if self.analysis:
            return not rel.startswith(("uploads/", "_raw_audio."))
        return rel.startswith(("clips_raw/", "output/")) or rel in {
            manifest[0] for manifest in EXPORT_MANIFESTS.values()
        }

    def _read_path(self, job_id: str, rel: str) -> str:
        staged = build_attempt_rel_path(self.token, rel)
        if self.storage.exists(job_id, staged):
            return staged
        if rel in {manifest[0] for manifest in EXPORT_MANIFESTS.values()} or rel.startswith("output/"):
            return staged
        if rel.startswith("uploads/") and not self.storage.exists(job_id, rel):
            return rel.removeprefix("uploads/")
        return rel

    def exists(self, job_id: str, rel: str) -> bool:
        return self.storage.exists(job_id, self._read_path(job_id, rel))

    def read_json(self, job_id: str, rel: str) -> Any:
        return self.storage.read_json(job_id, self._read_path(job_id, rel))

    def fetch_file(self, job_id: str, rel: str, dest: Path) -> Path:
        return self.storage.fetch_file(job_id, self._read_path(job_id, rel), dest)

    def write_json(self, job_id: str, rel: str, data: Any) -> str:
        key = self.storage.stage_attempt_json(job_id, self.token, rel, data)
        self.staged_files.add(rel)
        return key

    def save_file(self, job_id: str, rel: str, source: Path) -> str:
        if not self.can_stage(rel):
            return rel
        key = self.storage.stage_attempt_file(job_id, self.token, rel, source)
        self.staged_files.add(rel)
        return key


def run_sandbox_attempt() -> None:
    """Execute a staged block using the existing sandbox worker."""
    from app.tools.clipper.compute.sandbox_worker import RESULT_MARKER, execute_sandbox_block
    from app.platform.config import get_settings

    env = os.environ
    token = env["AUTOCLIPPER_EXPORT_LEASE"]
    settings = get_settings()
    storage = AttemptStorage(
        create_storage_adapter(settings), token, analysis=env["AUTOCLIPPER_STAGE_ANALYSIS"] == "1"
    )
    workspace_root = Path("/tmp/workspace/attempts") / token
    job_id = env["AUTOCLIPPER_JOB_ID"]
    block = env["AUTOCLIPPER_BLOCK"]
    raw_overrides = env.get("AUTOCLIPPER_CLIP_OVERRIDES_JSON")
    overrides = ClipOverrides.model_validate_json(raw_overrides) if raw_overrides else None
    if block == "clip_fetcher" and storage.exists(job_id, "04_clips_raw.json"):
        raw = RawClipsArtifact.model_validate(storage.read_json(job_id, "04_clips_raw.json"))
        ws = JobWorkspace(workspace_root, job_id)
        for item in raw.clips:
            if storage.exists(job_id, item.raw_path):
                storage.fetch_file(job_id, item.raw_path, ws.resolve_artifact_path(item.raw_path))
    result = execute_sandbox_block(
        job_id=job_id,
        block_name=block,
        source_type=env["AUTOCLIPPER_SOURCE_TYPE"],
        source_uri=env["AUTOCLIPPER_SOURCE_URI"],
        title=env["AUTOCLIPPER_TITLE"] or None,
        min_clip_sec=float(env["AUTOCLIPPER_MIN_CLIP_SEC"]),
        max_clip_sec=float(env["AUTOCLIPPER_MAX_CLIP_SEC"]),
        job_config=JobConfig.model_validate_json(env["AUTOCLIPPER_JOB_CONFIG_JSON"]),
        workspace_root=workspace_root,
        target_clip_id=env.get("AUTOCLIPPER_TARGET_CLIP_ID"),
        clip_overrides=overrides,
        allow_source_cache=False,
        billing_keys=json.loads(env.get("AUTOCLIPPER_BILLING_KEYS_JSON", "{}")),
        settings=settings,
        storage=storage,
    )
    print(f"{RESULT_MARKER}{json.dumps(result)}", flush=True)


class StagedSandboxComputeAdapter(E2BSandboxComputeAdapter):
    """Reuse the E2B compute lifecycle while staging writes inside the existing sandbox image."""

    def __init__(self, compute: E2BSandboxComputeAdapter) -> None:
        super().__init__(
            api_key=compute.api_key, template_id=compute.template_id, timeout_sec=compute.timeout_sec,
            max_active_sandboxes=compute.max_sandboxes, fetcher_execution_mode=compute.fetcher_execution_mode,
            settings=compute._settings, sandbox_factory=compute._sandbox_factory,
        )
        self._export_sandboxes: dict[str, tuple[str, Any]] = {}

    def _run_block_inside_sandbox(
        self, sbx: Any, block_name: str, ctx: BlockContext, cfg: Settings, storage: StorageAdapter,
        *, command_timeout_sec: int | None = None,
    ) -> dict[str, Any]:
        if not isinstance(storage, AttemptStorage):
            return super()._run_block_inside_sandbox(
                sbx, block_name, ctx, cfg, storage, command_timeout_sec=command_timeout_sec
            )
        envs = self._build_sandbox_envs(ctx, cfg, storage)
        envs.update(
            AUTOCLIPPER_EXPORT_LEASE=storage.token, AUTOCLIPPER_JOB_ID=ctx.job_id,
            AUTOCLIPPER_BLOCK=block_name, AUTOCLIPPER_STAGE_ANALYSIS="1" if storage.analysis else "0",
        )
        with self._sandbox_lock:
            self._export_sandboxes[storage.token] = (ctx.job_id, sbx)
        try:
            result = sbx.commands.run(
                "python3 -m app.tools.clipper.runner",
                cwd=SANDBOX_APP_DIR, envs=envs,
                timeout=float(max(self.timeout_sec, command_timeout_sec or 0, 600)),
            )
        finally:
            with self._sandbox_lock:
                self._export_sandboxes.pop(storage.token, None)
        stdout = getattr(result, "stdout", "") or ""
        if getattr(result, "exit_code", 0):
            detail = (getattr(result, "stderr", "") or stdout).strip()[-600:]
            raise RuntimeError(f"E2B block '{block_name}' failed: {detail}")
        parsed = _parse_worker_result(stdout)
        if parsed is None:
            raise RuntimeError(f"E2B block '{block_name}' returned no result")
        if storage.analysis:
            storage.staged_files.update(
                rel for rel in parsed.get("artifacts", []) if storage.can_stage(rel)
            )
        return parsed

    def cancel_export(self, token: str) -> None:
        with self._sandbox_lock:
            running = self._export_sandboxes.get(token)
        if running is not None:
            self._terminate_sandbox(running[1])

    def cancel_job(self, job_id: str) -> bool:
        with self._sandbox_lock:
            siblings = [sbx for jid, sbx in self._export_sandboxes.values() if jid == job_id]
        cancelled = super().cancel_job(job_id)
        for sbx in siblings:
            cancelled = self._terminate_sandbox(sbx) or cancelled
        return cancelled


def _valid_positive_duration(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    fval = float(value)
    if not math.isfinite(fval) or fval <= 0.0:
        return None
    return fval


class WorkerBusyError(RuntimeError):
    """Raised when synchronous execution is requested while all worker slots are busy."""


class JobNotFoundError(KeyError):
    """Raised when the requested job_id does not exist."""


class UnknownBlockError(KeyError):
    """Raised when the requested block_name is not one of the 6 Lego blocks."""


class JobCancelledError(RuntimeError):
    """Raised when a job is cancelled while queued or running."""


class UserActiveJobLimitError(RuntimeError):
    """Raised when a user attempts to run/enqueue a second concurrent active job (`1 User = 1 Active Job`)."""


class JobRunner:
    """Orchestrates Lego blocks, PostgreSQL queue dispatching, SSE events, and Storage/Compute adapters."""

    def __init__(
        self,
        repo: JobRepository,
        registry: BlockRegistry,
        jobs_dir: Path,
        *,
        storage: StorageAdapter | None = None,
        compute: ComputeAdapter | None = None,
        stale_after_sec: int = 1020,
        billing: BillingStore | None = None,
        settings: Settings | None = None,
        embedded_worker: bool = True,
    ) -> None:
        self.repo = repo
        self.billing = billing
        if billing is not None:
            self.repo.billing = billing
        self.settings = settings
        self.embedded_worker = embedded_worker
        self.registry = registry
        self.jobs_dir = Path(jobs_dir)
        self.storage = storage or LocalStorageAdapter(self.jobs_dir)
        if type(compute) is E2BSandboxComputeAdapter:
            compute = StagedSandboxComputeAdapter(compute)
        self.compute = compute or LocalComputeAdapter(max_concurrent=1)
        self._stale_after_sec = max(60, int(stale_after_sec))
        self._lease_ttl_sec = max(
            5, int(getattr(settings, "job_lease_ttl_sec", 120) or 120)
        )
        raw_hb = float(getattr(settings, "job_lease_heartbeat_sec", 30) or 30)
        self._lease_heartbeat_sec = max(
            1.0, min(raw_hb, max(1.0, self._lease_ttl_sec / 3.0))
        )
        if settings is not None and isinstance(self.repo, JobRepository):
            self.repo.default_lease_ttl_sec = self._lease_ttl_sec
        self._lock = asyncio.Lock()
        self._reserved_slots: int = 0
        self._pending_compute_slots: int = 0
        self._subscribers: dict[str, dict[asyncio.Queue[dict[str, Any]], asyncio.AbstractEventLoop]] = {}
        self._subscribers_lock = threading.Lock()
        self._dispatcher_task: asyncio.Task[None] | None = None
        self._active_tasks: set[asyncio.Task[Any]] = set()
        self._live_job_counts: dict[str, int] = {}
        self._active_leases: dict[str, str] = {}
        self._lost_lease_jobs: set[str] = set()
        self._live_lock = threading.Lock()
        if isinstance(self.compute, ComputeAdapter):
            self.compute.bind_erasure_repository(repo)

    def _get_active_lease(self, job_id: str) -> str | None:
        with self._live_lock:
            return self._active_leases.get(job_id)

    def _is_lease_lost(self, job_id: str) -> bool:
        with self._live_lock:
            return job_id in self._lost_lease_jobs

    def _verify_active_lease(self, job_id: str) -> str | None:
        """Verify that this worker still owns its active DB lease (if one is held)."""
        token = self._get_active_lease(job_id)
        if token is None:
            return None
        if self._is_lease_lost(job_id) or not self.repo.verify_job_lease(job_id, token):
            with self._live_lock:
                self._lost_lease_jobs.add(job_id)
            raise JobLeaseLostError(f"Lost active lease for job '{job_id}'")
        return token

    def _should_stop_compute(self, job_id: str) -> bool:
        return self._is_lease_lost(job_id) or self._is_cancelled(job_id)

    def publish_staged_artifact(
        self, job_id: str, attempt_token: str, rel_path: str
    ) -> str:
        """Fence on active DB lease before promoting a staged attempt artifact to committed storage."""
        if not self.repo.verify_job_lease(job_id, attempt_token):
            with self._live_lock:
                self._lost_lease_jobs.add(job_id)
            raise JobLeaseLostError(
                f"Cannot publish '{rel_path}': lease lost for job '{job_id}'"
            )
        return self.storage.publish_attempt_artifact(job_id, attempt_token, rel_path)

    @asynccontextmanager
    async def _lease_heartbeat(
        self,
        job_id: str,
        lease_token: str | None,
        *,
        queue_id: str | None = None,
    ) -> AsyncIterator[None]:
        """Periodically renew `jobs.lease_expires_at` and cancel compute immediately if ownership is lost."""
        if not isinstance(lease_token, str) or not lease_token:
            yield
            return

        with self._live_lock:
            self._active_leases[job_id] = lease_token
            self._lost_lease_jobs.discard(job_id)

        async def _beat() -> None:
            while True:
                await asyncio.sleep(self._lease_heartbeat_sec)
                try:
                    renewed = await asyncio.to_thread(
                        self.repo.renew_job_lease,
                        job_id,
                        lease_token,
                        lease_ttl_sec=self._lease_ttl_sec,
                        queue_id=queue_id,
                    )
                except Exception:
                    continue
                if not renewed:
                    with self._live_lock:
                        self._lost_lease_jobs.add(job_id)
                    try:
                        self.compute.cancel_job(job_id)
                    except Exception:
                        pass
                    return

        beat_task = asyncio.create_task(_beat())
        try:
            yield
        finally:
            beat_task.cancel()
            with suppress(asyncio.CancelledError):
                await beat_task
            with self._live_lock:
                if self._active_leases.get(job_id) == lease_token:
                    del self._active_leases[job_id]
                self._lost_lease_jobs.discard(job_id)

    def is_job_live(self, job_id: str) -> bool:
        with self._live_lock:
            return job_id in self._live_job_counts

    def _mark_job_live(self, job_id: str) -> None:
        with self._live_lock:
            self._live_job_counts[job_id] = self._live_job_counts.get(job_id, 0) + 1

    def _unmark_job_live(self, job_id: str) -> None:
        with self._live_lock:
            remaining = self._live_job_counts[job_id] - 1
            if remaining:
                self._live_job_counts[job_id] = remaining
            else:
                del self._live_job_counts[job_id]

    @contextmanager
    def job_activity(
        self, job_id: str, *, user_id: str | None = None,
        validate: Callable[[Connection, dict[str, Any]], None] | None = None,
        claim: dict[str, Any] | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Register live work under the lock also used to check erasure eligibility."""
        marked = False
        try:
            with self.repo.locked_job(job_id, user_id=user_id) as (conn, job):
                if claim is not None and not self.repo.queue_claim_is_current(conn, claim):
                    raise JobNotFoundError("Queue claim is no longer active")
                if validate is not None:
                    validate(conn, job)
                self._mark_job_live(job_id)
                marked = True
            yield job
        except JobRecordNotFoundError as exc:
            raise JobNotFoundError(str(exc)) from exc
        finally:
            if marked:
                self._unmark_job_live(job_id)

    def reconcile_stale_jobs(
        self,
        *,
        stale_after_sec: int | None = None,
        reason: str = "Interrupted: stale running job reconciled",
    ) -> list[str]:
        """Reconcile orphaned running jobs/blocks/queue items not owned by any live local task."""
        threshold = (
            self._stale_after_sec
            if stale_after_sec is None
            else max(1, int(stale_after_sec))
        )
        reconciled = self.repo.reconcile_stale_jobs(
            stale_after_sec=threshold,
            is_live=self.is_job_live,
            reason=reason,
            completed_charges=self._completed_charges if self.billing is not None else None,
        )
        for jid in reconciled:
            self._broadcast(jid)
        return reconciled

    @property
    def _occupied_slots(self) -> int:
        sync_slot = 1 if self._lock.locked() else 0
        return max(
            self.compute.active_sandboxes + self._pending_compute_slots,
            self._reserved_slots + sync_slot,
        )

    @property
    def is_busy(self) -> bool:
        return self._lock.locked() or self._occupied_slots >= self.compute.max_sandboxes

    def _build_workspace(self, job_id: str) -> JobWorkspace:
        ws = JobWorkspace(self.jobs_dir, job_id)
        if self.storage.backend_name == "local":
            ws.ensure_dirs()
        return ws

    def _check_block_prerequisites(self, job_id: str, block_name: str) -> None:
        adapter = self.registry.get_active(block_name)
        missing = [
            req
            for req in adapter.required_artifacts
            if not self.storage.exists(job_id, req)
        ]
        if missing:
            raise MissingPrerequisiteError(
                f"Block '{block_name}' requires missing artifact(s): {', '.join(missing)}"
            )

    def _enforce_user_active_limit(self, job: dict[str, Any]) -> None:
        user_id = job.get("user_id")
        if user_id and self.repo.has_active_job_for_user(
            str(user_id), exclude_job_id=job["job_id"]
        ):
            raise UserActiveJobLimitError(
                f"User '{user_id}' already has an active job in progress (1 User = 1 Active Job)"
            )

    def enrich_job(self, job: dict[str, Any]) -> dict[str, Any]:
        """Attach current storage artifact filenames, queue position, and user-friendly error fields."""
        job_id = job["job_id"]
        enriched = dict(job)
        enriched.pop("billing_pending", None)
        enriched.pop("lease_token", None)
        enriched.pop("lease_expires_at", None)
        enriched["artifacts"] = self.storage.list_files(job_id)
        q_pos = self.repo.get_queue_position(job_id)
        if q_pos is not None:
            enriched["queue_position"] = q_pos

        enriched_blocks: list[dict[str, Any]] = []
        first_failed_msg: str | None = None
        for blk in enriched.get("blocks") or []:
            b_copy = dict(blk)
            if b_copy.get("status") == "failed" and b_copy.get("error_message"):
                enrich_error_fields(b_copy, str(b_copy["error_message"]))
                if first_failed_msg is None:
                    first_failed_msg = str(b_copy["error_message"])
            enriched_blocks.append(b_copy)
        enriched["blocks"] = enriched_blocks

        if enriched.get("status") == "failed":
            raw_job_err = first_failed_msg or enriched.get("error_message")
            if raw_job_err:
                enrich_error_fields(enriched, str(raw_job_err))

        enriched_clips: list[dict[str, Any]] = []
        for clip in enriched.get("clips") or []:
            c_copy = dict(clip)
            if c_copy.get("render_status") == "failed" and c_copy.get("render_error"):
                enrich_error_fields(c_copy, str(c_copy["render_error"]))
            enriched_clips.append(c_copy)
        enriched["clips"] = enriched_clips
        enriched["export_summary"] = self.export_summary(enriched_clips)
        if (
            enriched.get("status") == "awaiting_selection"
            and (enriched.get("telemetry") or {}).get("auto_export_paused_reason") == "insufficient_credits"
        ):
            enriched["error_code"] = "insufficient_credits"
        return enriched

    @staticmethod
    def export_summary(clips: list[dict[str, Any]]) -> dict[str, int]:
        summary = dict.fromkeys(("draft", "queued", "exporting", "exported", "failed", "cancelled"), 0)
        legacy_statuses = {"ready": "exported", "rendering": "exporting"}
        for clip in clips:
            status = clip.get("render_status", "ready")
            latest = clip.get("latest_export")
            if latest and status == "rendering":
                status = latest["status"]
            status = legacy_statuses.get(status, status)
            if status in summary:
                summary[status] += 1
        return {"total": len(clips), **summary}

    def subscribe(self, job_id: str) -> asyncio.Queue[dict[str, Any]]:
        """Register an SSE subscriber with the event loop that owns its queue."""
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        with self._subscribers_lock:
            self._subscribers.setdefault(job_id, {})[q] = asyncio.get_running_loop()
        return q

    def unsubscribe(self, job_id: str, q: asyncio.Queue[dict[str, Any]]) -> None:
        with self._subscribers_lock:
            subs = self._subscribers.get(job_id)
            if subs:
                subs.pop(q, None)
                if not subs:
                    self._subscribers.pop(job_id, None)

    def _broadcast(self, job_id: str) -> dict[str, Any] | None:
        job = self.repo.get_job(job_id)
        if job is None:
            return None
        snapshot = self.enrich_job(job)
        if self.repo.append_job_event(job_id, snapshot) is None:
            return None
        with self._subscribers_lock:
            subscribers = list(self._subscribers.get(job_id, {}).items())
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None
        for queue, loop in subscribers:
            if loop is current_loop:
                queue.put_nowait(snapshot)
            elif not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(queue.put_nowait, snapshot)
                except RuntimeError:
                    # A disconnected client's loop may close during publication.
                    pass
        return snapshot

    def startup_recover(self) -> int:
        """Reset any orphaned `running` jobs/blocks from a previous server crash."""
        return self.repo.recover_orphaned_jobs(
            "Interrupted by server restart",
            completed_charges=self._completed_charges if self.billing is not None else None,
            on_recovered=self._broadcast,
        )

    def _check_credit_preflight(
        self, job: dict[str, Any], *, duration_sec: float | None = None
    ) -> None:
        if self.billing is None or not job.get("user_id"):
            return
        known_duration = _valid_positive_duration(duration_sec)
        if known_duration is None:
            job_id = job.get("job_id")
            if job_id and self.storage.exists(job_id, "01_meta.json"):
                try:
                    meta = self.storage.read_json(job_id, "01_meta.json")
                    if isinstance(meta, dict):
                        known_duration = _valid_positive_duration(meta.get("duration_sec"))
                except Exception:
                    known_duration = None
        if known_duration is None:
            known_duration = _valid_positive_duration(job.get("source_duration_sec"))
        required = (
            analysis_cost(known_duration, self.settings)
            if known_duration is not None
            else analysis_cost(1, self.settings)
        )
        if self.billing.get_balance(job["user_id"]) < required:
            raise InsufficientCreditsError()

    def _completed_charges(self, job_id: str) -> set[str]:
        """Read the charge receipts published with this attempt's outputs."""
        completed: set[str] = set()
        try:
            plan = ClipsPlanArtifact.model_validate(self.storage.read_json(job_id, "03_clips_plan.json"))
            if plan.billing_key:
                completed.add(plan.billing_key)
        except (FileNotFoundError, ValueError):
            pass
        try:
            manifest = RenderManifestArtifact.model_validate(
                self.storage.read_json(job_id, "06_render_manifest.json")
            )
            completed.update(item.billing_key for item in manifest.outputs if item.billing_key)
        except (FileNotFoundError, ValueError):
            pass
        return completed

    def _settle_charges(self, job_id: str, scopes: set[str]) -> None:
        if self.billing is not None:
            job = self.repo.get_job(job_id)
            if job and scopes.intersection(job["billing_pending"].values()):
                self.repo.settle_billing(job_id, scopes, self._completed_charges(job_id))

    def _analysis_price(self, job_id: str) -> int:
        try:
            meta = self.storage.read_json(job_id, "01_meta.json")
            duration = meta["duration_sec"]
        except (FileNotFoundError, KeyError, TypeError, ValueError) as exc:
            raise ValueError("01_meta.json requires a positive, finite duration_sec") from exc
        return analysis_cost(duration, self.settings)

    def _charge_render(self, ctx: BlockContext, clip_ids: list[str]) -> None:
        keys = self.repo.charge_render_batch(
            ctx.job_id, clip_ids, render_cost(ctx.job_config.output_resolution, self.settings)
        )
        for clip_id in set(ctx.billing_keys) - {""}:
            del ctx.billing_keys[clip_id]
        ctx.billing_keys.update(keys)

    def _before_block(self, job: dict[str, Any], ctx: BlockContext, block_name: str) -> None:
        if self.billing is None or not job.get("user_id"):
            return
        if block_name in ("transcriber", "curator") and "" not in ctx.billing_keys:
            key = self.repo.charge_analysis(ctx.job_id, self._analysis_price(ctx.job_id))
            if key is not None:
                ctx.billing_keys[""] = key
        elif block_name == "clip_fetcher":
            plan = ClipsPlanArtifact.model_validate(self.storage.read_json(ctx.job_id, "03_clips_plan.json"))
            selected = ctx.job_config.selected_clip_ids
            if selected is None:
                if ctx.job_config.process_mode == "review":
                    raise JobStateConflictError("Review Mode requires a confirmed clip selection")
                limit = plan.target_max_clips or ctx.job_config.max_clips or len(plan.clips)
                clip_ids = [clip.clip_id for clip in plan.clips[:limit]]
            else:
                clip_ids = [clip.clip_id for clip in plan.clips if clip.clip_id in selected]
            self._charge_render(ctx, clip_ids)
        elif block_name in ("reframer", "renderer") and not any(ctx.billing_keys):
            self._charge_fetched_clips(ctx)

    def _charge_fetched_clips(self, ctx: BlockContext) -> None:
        raw = RawClipsArtifact.model_validate(self.storage.read_json(ctx.job_id, "04_clips_raw.json"))
        selected = ctx.job_config.selected_clip_ids
        if ctx.job_config.process_mode == "review" and selected is None:
            raise JobStateConflictError("Review Mode requires a confirmed clip selection")
        clip_ids = [clip.clip_id for clip in raw.clips if selected is None or clip.clip_id in selected]
        self._charge_render(ctx, clip_ids)

    def _after_block(self, job: dict[str, Any], ctx: BlockContext, block_name: str) -> None:
        self._verify_active_lease(ctx.job_id)
        if self.billing is None or not job.get("user_id"):
            return
        if block_name == "ingestor":
            price = self._analysis_price(ctx.job_id)
            already_paid = (
                isinstance(self.repo, JobRepository)
                and self.repo.has_active_analysis_charge(ctx.job_id, job["user_id"])
            )
            if (
                "" not in ctx.billing_keys
                and not already_paid
                and self.billing.get_balance(job["user_id"]) < price
            ):
                raise InsufficientCreditsError()
        elif block_name == "curator":
            self._settle_charges(ctx.job_id, {"analysis"})
        elif block_name == "clip_fetcher":
            self._charge_fetched_clips(ctx)
        elif block_name == "renderer":
            self._settle_charges(ctx.job_id, {"render"})

    def enqueue(self, job_id: str, action: str = "run_all", *, user_id: str | None = None) -> dict[str, Any]:
        """Enqueue a job for asynchronous background execution and broadcast its `queued` state."""
        if action != "run_all" and not (
            action.startswith("run_block:") and action.split(":", 1)[1] in BLOCK_ORDER
        ):
            raise UnknownBlockError(f"Unknown job action: {action}")
        with self.job_activity(job_id, user_id=user_id):
            job = self.repo.get_job(job_id)
            assert job is not None
            if isinstance(self.repo, JobRepository):
                self.repo.require_upload_ready(job)
            if action == "run_all" and job.get("analysis_status") == "completed" and (
                job["status"] in ("completed", "awaiting_selection", "running", "cancelled")
            ):
                return self.enrich_job(job)
            if job.get("analysis_status") != "completed":
                self._check_credit_preflight(job)
            self._enforce_user_active_limit(job)
            try:
                self.repo.enqueue_job(job_id, action=action)
            except JobRecordNotFoundError as exc:
                raise JobNotFoundError(str(exc)) from exc
            snapshot = self._broadcast(job_id)
            if snapshot is None:
                raise JobNotFoundError(f"Job not found: {job_id}")
            self._ensure_dispatcher_awake()
            return snapshot

    def delete_job(self, job_id: str, *, user_id: str) -> bool:
        storage = self.storage

        def abort_active_uploads(conn: Connection, locked_job_id: str) -> None:
            if not isinstance(storage, R2StorageAdapter):
                return
            for session in self.repo.list_active_upload_sessions(locked_job_id, conn):
                if session["backend"] != "r2" or not session["r2_multipart_upload_id"]:
                    continue
                try:
                    storage.abort_multipart_upload(
                        locked_job_id, session["staging_key"], session["r2_multipart_upload_id"]
                    )
                except Exception:
                    logger.warning("Tracked multipart abort failed for job %s", locked_job_id)

        return self.repo.delete_job_if_inactive(
            job_id, user_id=user_id, is_live=self.is_job_live,
            cleanup_location=storage.cleanup_location(self.jobs_dir),
            r2=storage.backend_name == "r2", before_delete=abort_active_uploads,
        )

    def enqueue_clip_rerender(
        self, job_id: str, clip_id: str, start_block: str
    ) -> dict[str, Any]:
        return self.request_clip_rerender(
            job_id, clip_id, lambda _job, clip: (clip["overrides"], start_block)
        )

    def request_clip_rerender(
        self,
        job_id: str,
        clip_id: str,
        prepare_rerender: Callable[[dict[str, Any], dict[str, Any]], tuple[dict[str, Any], str]],
        *, user_id: str | None = None,
    ) -> dict[str, Any]:
        """Atomically update and enqueue a clip, then publish the committed state."""
        with self.job_activity(job_id, user_id=user_id):
            try:
                self.repo.enqueue_clip_rerender_atomic(
                    job_id, clip_id, prepare_rerender,
                    lambda resolution: rerender_cost(resolution, self.settings),
                )
            except JobRecordNotFoundError as exc:
                raise JobNotFoundError(str(exc)) from exc
            snapshot = self._broadcast(job_id)
            if snapshot is None:
                raise JobNotFoundError(f"Job not found: {job_id}")
            self._ensure_dispatcher_awake()
            return snapshot

    def compute_clip_required_blocks(
        self,
        job_id: str,
        clip_id: str,
        new_overrides: ClipOverrides,
        *,
        prev_overrides: ClipOverrides | None = None,
    ) -> list[str]:
        """Compute minimal downstream blocks required for `new_overrides` on `clip_id`."""
        artifacts = self.load_clip_rerender_artifacts(job_id, clip_id)
        job = (self.repo.get_job(job_id) or {}) if artifacts["raw_exists"] else {}
        return self.compute_clip_required_blocks_from_artifacts(
            job_config=job.get("job_config") or {},
            clip_id=clip_id,
            new_overrides=new_overrides,
            prev_overrides=prev_overrides,
            artifacts=artifacts,
        )

    def load_clip_rerender_artifacts(self, job_id: str, clip_id: str) -> dict[str, Any]:
        """Load the storage inputs for evaluating a clip rerender."""
        raw_exists = self.storage.exists(job_id, f"clips_raw/{clip_id}.mp4")
        source_duration_sec = 0.0
        source_height: int | None = None
        if self.storage.exists(job_id, "01_meta.json"):
            try:
                meta = MetaArtifact.model_validate(self.storage.read_json(job_id, "01_meta.json"))
                source_duration_sec = float(meta.duration_sec or 0.0)
                source_height = meta.source_height
            except Exception:
                source_duration_sec = 0.0
                source_height = None

        cand = None
        if self.storage.exists(job_id, "03_clips_plan.json"):
            try:
                plan = ClipsPlanArtifact.model_validate(
                    self.storage.read_json(job_id, "03_clips_plan.json")
                )
                cand = next((c for c in plan.clips if c.clip_id == clip_id), None)
            except Exception:
                cand = None

        raw_item = None
        if self.storage.exists(job_id, "04_clips_raw.json"):
            try:
                raw_art = RawClipsArtifact.model_validate(
                    self.storage.read_json(job_id, "04_clips_raw.json")
                )
                raw_item = next((r for r in raw_art.clips if r.clip_id == clip_id), None)
            except Exception:
                raw_item = None

        crop_plan_item = None
        if self.storage.exists(job_id, "04_crop_plan.json"):
            try:
                crop_art = CropPlanArtifact.model_validate(
                    self.storage.read_json(job_id, "04_crop_plan.json")
                )
                crop_plan_item = next((p for p in crop_art.plans if p.clip_id == clip_id), None)
            except Exception:
                crop_plan_item = None

        return {
            "raw_exists": raw_exists,
            "source_duration_sec": source_duration_sec,
            "source_height": source_height,
            "plan_clip": cand,
            "raw_item": raw_item,
            "crop_plan_item": crop_plan_item,
        }

    def compute_clip_required_blocks_from_artifacts(
        self,
        *,
        job_config: dict[str, Any] | JobConfig,
        clip_id: str,
        new_overrides: ClipOverrides,
        prev_overrides: ClipOverrides | None = None,
        artifacts: dict[str, Any],
    ) -> list[str]:
        """Compute the required blocks from already-loaded inputs for this clip."""
        cfg = JobConfig.model_validate(job_config)
        target_res = new_overrides.output_resolution or cfg.output_resolution
        source_height = artifacts.get("source_height")
        if target_res == "1080p" and source_height is not None and int(source_height) < 1080:
            raise ValueError("Source video resolution does not support honest 1080p export")

        if not artifacts["raw_exists"]:
            return ["clip_fetcher", "reframer", "renderer"]

        source_duration_sec = artifacts["source_duration_sec"]
        cand = artifacts["plan_clip"]
        raw_item = artifacts["raw_item"]
        if raw_item is None:
            return ["clip_fetcher", "reframer", "renderer"]

        if target_res == "1080p" and raw_item.video_height is not None and int(raw_item.video_height) < 1080:
            return ["clip_fetcher", "reframer", "renderer"]

        trim_changed = False
        if cand is not None:
            target_spans = apply_clip_trim_overrides(
                cand.spans,
                new_overrides,
                source_duration_sec=source_duration_sec,
            )
            cur_spans = raw_item.spans or cand.spans
            if cur_spans and (
                abs(target_spans[0].start - cur_spans[0].start) > 1e-3
                or abs(target_spans[-1].end - cur_spans[-1].end) > 1e-3
            ):
                trim_changed = True
                inward_single_span = (
                    len(target_spans) == 1
                    and raw_item.buffer_start_sec - 1e-3 <= target_spans[0].start
                    and target_spans[0].end <= raw_item.buffer_end_sec + 1e-3
                )
                if not inward_single_span:
                    return ["clip_fetcher", "reframer", "renderer"]
        elif prev_overrides is not None and (
            new_overrides.trim_start_sec != prev_overrides.trim_start_sec
            or new_overrides.trim_end_sec != prev_overrides.trim_end_sec
        ):
            return ["clip_fetcher", "reframer", "renderer"]

        crop_plan_item = artifacts["crop_plan_item"]
        if crop_plan_item is None:
            return ["reframer", "renderer"]

        baseline_framing = (cand.suggested_framing if cand and cand.suggested_framing else cfg.framing_mode)
        target_framing = new_overrides.framing_mode or baseline_framing
        all_fit_blur = all(s.layout == "fit_blur" for s in crop_plan_item.shots)
        if target_framing == "fit_blur" and not all_fit_blur:
            return ["reframer", "renderer"]
        if target_framing != "fit_blur" and all_fit_blur:
            return ["reframer", "renderer"]
        if trim_changed and target_framing != "fit_blur":
            return ["reframer", "renderer"]

        return ["renderer"]

    def cancel(self, job_id: str, *, user_id: str | None = None) -> dict[str, Any]:
        """Cancel a queued, running, or awaiting_selection job in PostgreSQL and kill live compute."""
        with self.job_activity(job_id, user_id=user_id):
            updated = self.repo.cancel_job(
                job_id, completed_charges=self._completed_charges if self.billing is not None else None
            )
            assert updated is not None
            try:
                self.compute.cancel_job(job_id)
            except Exception:
                pass
            snapshot = self._broadcast(job_id)
            assert snapshot is not None
            return snapshot

    def _is_cancelled(self, job_id: str) -> bool:
        """Stateless PostgreSQL-backed cancellation check (safe across multiple workers)."""
        job = self.repo.get_job(job_id)
        return job is not None and job.get("status") == "cancelled"

    def _ensure_dispatcher_awake(self) -> None:
        if not self.embedded_worker:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._dispatcher_task is None or self._dispatcher_task.done():
            self._dispatcher_task = loop.create_task(self.drain_queue_once())

    def _reserve_slot(self) -> tuple[Callable[[], None], Callable[..., None]]:
        self._reserved_slots += 1
        self._pending_compute_slots += 1
        entered_compute = False
        released = False

        def on_compute_enter() -> None:
            nonlocal entered_compute
            if not entered_compute and not released:
                entered_compute = True
                self._pending_compute_slots = max(0, self._pending_compute_slots - 1)

        def on_slot_release(_t: Any = None) -> None:
            nonlocal released
            if not released:
                on_compute_enter()
                released = True
                self._reserved_slots = max(0, self._reserved_slots - 1)

        return on_compute_enter, on_slot_release

    async def drain_queue_once(self) -> int:
        if not self.embedded_worker:
            return 0
        return await self.worker_drain_once()

    async def worker_drain_once(self, *, on_slot_available: Callable[[], None] | None = None) -> int:
        """Claim and execute queued items up to `compute.max_sandboxes` concurrency."""
        dispatched = 0
        while self._occupied_slots < self.compute.max_sandboxes:
            on_compute_enter, on_slot_release = self._reserve_slot()
            try:
                item = self.repo.claim_next_queue_item()
            except BaseException:
                on_slot_release()
                raise
            if item is None:
                on_slot_release()
                break

            work = self._process_queue_item(
                item, on_compute_enter=on_compute_enter, on_slot_release=on_slot_release
            )
            try:
                task = asyncio.create_task(work)
            except BaseException:
                on_slot_release()
                work.close()
                raise
            self._active_tasks.add(task)
            task.add_done_callback(self._active_tasks.discard)
            task.add_done_callback(on_slot_release)
            if on_slot_available is not None:
                task.add_done_callback(lambda _: on_slot_available())
            dispatched += 1
        return dispatched

    async def wait_for_dispatched_tasks(self, *, grace_sec: float | None = None) -> None:
        tasks = tuple(self._active_tasks)
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=grace_sec)
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _process_queue_item(
        self,
        item: dict[str, Any],
        *,
        on_compute_enter: Callable[[], None] | None = None,
        on_slot_release: Callable[[], None] | None = None,
    ) -> None:
        queue_id = item["queue_id"]
        job_id = item["job_id"]
        action = str(item.get("action") or "run_all")
        raw_lease = item.get("lease_token")
        lease_token = raw_lease if isinstance(raw_lease, str) and raw_lease else None

        def _complete_queue(status: str, error_message: str | None = None) -> None:
            if lease_token is not None:
                self.repo.complete_queue_item(
                    queue_id,
                    status=status,
                    error_message=error_message,
                    lease_token=lease_token,
                    release_lease=True,
                )
            elif error_message is not None:
                self.repo.complete_queue_item(
                    queue_id, status=status, error_message=error_message
                )
            else:
                self.repo.complete_queue_item(queue_id, status=status)

        try:
            with self.job_activity(job_id, claim=item):
                if item.get("export_id") is not None:
                    await self._run_clip_export(item, on_compute_enter=on_compute_enter)
                    return
                async with self._lease_heartbeat(job_id, lease_token, queue_id=queue_id):
                    try:
                        if self._is_cancelled(job_id):
                            _complete_queue("cancelled")
                            self._broadcast(job_id)
                            return

                        if action.startswith("run_block:"):
                            block_name = action.split(":", 1)[1]
                            await self._run_block_internal(
                                job_id, block_name, on_compute_enter=on_compute_enter
                            )
                        elif action.startswith("rerender_clip:"):
                            _, clip_id, start_block = action.split(":", 2)
                            await self._run_single_clip_rerender(
                                job_id, clip_id, start_block, queue_id=queue_id,
                                resolution=item.get("render_resolution"), on_compute_enter=on_compute_enter,
                            )
                        elif action == "resume_from_clip_fetcher":
                            await self._run_pipeline_internal(
                                job_id, start_from="clip_fetcher", on_compute_enter=on_compute_enter
                            )
                        else:
                            await self._run_pipeline_internal(
                                job_id, start_from="ingestor", on_compute_enter=on_compute_enter
                            )

                        if self._is_cancelled(job_id):
                            _complete_queue("cancelled")
                        else:
                            self._verify_active_lease(job_id)
                            _complete_queue("completed")
                    except JobLeaseLostError:
                        return
                    except asyncio.CancelledError:
                        if not self._is_lease_lost(job_id):
                            if self.billing is not None and not action.startswith("rerender_clip:"):
                                self.repo.cancel_job(job_id, completed_charges=self._completed_charges)
                            _complete_queue("cancelled")
                            self._broadcast(job_id)
                        raise
                    except Exception as exc:
                        if self._is_lease_lost(job_id):
                            return
                        self._settle_charges(
                            job_id, {queue_id} if action.startswith("rerender_clip:") else {"analysis", "render"}
                        )
                        if self._is_cancelled(job_id) or isinstance(exc, (JobCancelledError, IngestCancelledError)):
                            _complete_queue("cancelled")
                        else:
                            _complete_queue("failed", error_message=str(exc))
                            if not action.startswith("rerender_clip:"):
                                if action.startswith("run_block:"):
                                    self._fail_queued_block(job_id, action.split(":", 1)[1], str(exc))
                                job = self.repo.get_job(job_id)
                                if job is not None and job.get("status") in ("queued", "running"):
                                    self.repo.update_job_status(job_id, "failed", unless_cancelled=True)
                    self._broadcast(job_id)
        except JobNotFoundError:
            if lease_token is not None and item.get("export_id") is None:
                with suppress(Exception):
                    self.repo.release_job_lease(job_id, lease_token)
            return
        finally:
            if lease_token is not None and item.get("export_id") is None:
                with suppress(Exception):
                    self.repo.release_job_lease(job_id, lease_token)
            if on_slot_release is not None:
                on_slot_release()
            self._ensure_dispatcher_awake()

    def _fail_queued_block(self, job_id: str, block_name: str, error: str) -> None:
        if block_name not in BLOCK_ORDER:
            return
        job = self.repo.get_job(job_id)
        if job is None:
            return
        block = next((b for b in job["blocks"] if b["block_name"] == block_name), {})
        if block.get("status") in ("failed", "cancelled"):
            return
        adapter = self.registry.get_active(block_name)
        self.repo.update_block_state(
            job_id=job_id,
            block_name=block_name,
            status="failed",
            adapter_name=adapter.adapter_name,
            mode=adapter.mode,
            output_artifact=adapter.output_artifact,
            error_message=error,
        )

    def _acquire_sync_lease(
        self, job_id: str, *, user_id: str | None = None, require_upload_ready: bool = False
    ) -> str | None:
        """Acquire a DB job lease for synchronous execution, raising `WorkerBusyError` on conflict."""
        if not isinstance(self.repo, JobRepository):
            return None
        token = self.repo.acquire_job_lease(
            job_id, user_id=user_id, lease_ttl_sec=self._lease_ttl_sec,
            require_upload_ready=require_upload_ready,
        )
        if token is None:
            raise WorkerBusyError(
                f"Job '{job_id}' already has an active lease or pending queued work"
            )
        return token

    async def run_block(self, job_id: str, block_name: str, *, user_id: str | None = None) -> dict[str, Any]:
        """Run a single block synchronously under the worker lock and PostgreSQL job lease."""
        if block_name not in BLOCK_ORDER:
            raise UnknownBlockError(f"Unknown block: {block_name}")

        try:
            with self.job_activity(job_id, user_id=user_id) as job:
                if block_name == "ingestor" and isinstance(self.repo, JobRepository):
                    self.repo.require_upload_ready(job)
                if job.get("analysis_status") != "completed":
                    self._check_credit_preflight(job)
                self._enforce_user_active_limit(job)
                if self.is_busy:
                    raise WorkerBusyError("Worker is currently busy running another block")
                async with self._lock:
                    lease_token = self._acquire_sync_lease(
                        job_id, user_id=user_id, require_upload_ready=block_name == "ingestor"
                    )
                    try:
                        async with self._lease_heartbeat(job_id, lease_token):
                            return await self._run_block_internal(job_id, block_name)
                    finally:
                        if lease_token is not None:
                            self.repo.release_job_lease(job_id, lease_token)
        finally:
            self._ensure_dispatcher_awake()

    async def run_all(
        self, job_id: str, *, start_from: str = "ingestor", user_id: str | None = None
    ) -> dict[str, Any]:
        """Run all 6 Lego blocks synchronously under the worker lock and PostgreSQL job lease."""
        try:
            with self.job_activity(job_id, user_id=user_id) as job:
                if isinstance(self.repo, JobRepository):
                    self.repo.require_upload_ready(job)
                if job.get("analysis_status") != "completed":
                    self._check_credit_preflight(job)
                self._enforce_user_active_limit(job)
                if self.is_busy:
                    raise WorkerBusyError("Worker is currently busy running another block")
                async with self._lock:
                    lease_token = self._acquire_sync_lease(job_id, user_id=user_id, require_upload_ready=True)
                    try:
                        async with self._lease_heartbeat(job_id, lease_token):
                            return await self._run_pipeline_internal(job_id, start_from=start_from, inline=True)
                    finally:
                        if lease_token is not None:
                            self.repo.release_job_lease(job_id, lease_token)
        finally:
            self._ensure_dispatcher_awake()

    async def _run_block_internal(
        self,
        job_id: str,
        block_name: str,
        *,
        on_compute_enter: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        job = self.repo.get_job(job_id)
        if job is None:
            raise JobNotFoundError(f"Job not found: {job_id}")
        if block_name in BLOCK_ORDER[:3] and job.get("analysis_status") == "completed":
            return self.enrich_job(job)
        await self._execute_single_block(job, block_name, on_compute_enter=on_compute_enter)
        if not self._is_cancelled(job_id):
            self._verify_active_lease(job_id)
        refreshed = self.repo.get_job(job_id)
        assert refreshed is not None
        self._recompute_job_status(refreshed)
        snapshot = self._broadcast(job_id)
        assert snapshot is not None
        return snapshot

    def _load_saved_clip_overrides(self, job_id: str) -> dict[str, ClipOverrides]:
        """Load persisted per-clip draft/polish overrides from `job_clips`."""
        if not isinstance(self.repo, JobRepository):
            return {}
        saved: dict[str, ClipOverrides] = {}
        try:
            rows = self.repo.list_job_clips(job_id=job_id)
        except Exception:
            return {}
        for row in rows:
            raw_ov = row.get("overrides")
            if isinstance(raw_ov, dict) and raw_ov:
                try:
                    ov = ClipOverrides.model_validate(raw_ov)
                except Exception:
                    continue
                if (
                    ov.subtitle_preset is not None
                    or ov.subtitle_style is not None
                    or ov.framing_mode is not None
                    or ov.output_resolution is not None
                    or ov.trim_start_sec is not None
                    or ov.trim_end_sec is not None
                    or ov.word_edits
                ):
                    saved[str(row["clip_id"])] = ov
        return saved

    async def _run_pipeline_internal(
        self,
        job_id: str,
        *,
        start_from: str = "ingestor",
        on_compute_enter: Callable[[], None] | None = None,
        inline: bool = False,
    ) -> dict[str, Any]:
        job = self.repo.get_job(job_id)
        if job is None:
            raise JobNotFoundError(f"Job not found: {job_id}")

        cfg = JobConfig.model_validate(job.get("job_config") or {})
        if start_from == "ingestor" and job.get("analysis_status") == "completed":
            if job["status"] in ("completed", "awaiting_selection") or any(
                clip.get("latest_export") for clip in job.get("clips", [])
            ):
                return self.enrich_job(job)
        self.repo.update_job_status(job_id, "running", unless_cancelled=True)
        self.repo.update_job_telemetry(
            job_id, {"compute_backend": self.compute.backend_name}
        )
        self._broadcast(job_id)

        if start_from == "clip_fetcher":
            saved_overrides = self._load_saved_clip_overrides(job_id)
            selected_ids = list(cfg.selected_clip_ids or [])
            relevant_overrides = (
                {cid: ov for cid, ov in saved_overrides.items() if cid in selected_ids}
                if selected_ids
                else saved_overrides
            )
            ctx_fields = getattr(BlockContext, "__dataclass_fields__", {})
            if (
                relevant_overrides
                and "clip_overrides_by_id" not in ctx_fields
                and len(selected_ids) == 1
                and selected_ids[0] in relevant_overrides
            ):
                cid = selected_ids[0]
                await self._execute_media_batch_blocks(
                    job,
                    SANDBOX_MEDIA_BATCH_BLOCKS,
                    on_compute_enter=on_compute_enter,
                    target_clip_id=cid,
                    clip_overrides=relevant_overrides[cid],
                )
            else:
                await self._execute_media_batch_blocks(
                    job, SANDBOX_MEDIA_BATCH_BLOCKS, on_compute_enter=on_compute_enter
                )
                if relevant_overrides and "clip_overrides_by_id" not in ctx_fields and not self._should_stop_compute(job_id):
                    workspace = self._build_workspace(job_id)
                    for cid, ov in relevant_overrides.items():
                        self._verify_active_lease(job_id)
                        clip_ctx = self._build_context(
                            job, workspace, target_clip_id=cid, clip_overrides=ov
                        )
                        await drain_on_cancel(
                            self.compute.execute_media_batch(
                                SANDBOX_MEDIA_BATCH_BLOCKS,
                                clip_ctx,
                                self.registry,
                                self.storage,
                                cancel_check=lambda: self._should_stop_compute(job_id),
                            )
                        )
                    if not self._should_stop_compute(job_id):
                        self._persist_job_clips_summary(job)
        elif start_from == "ingestor":
            if job.get("analysis_status") != "completed":
                self.repo.update_analysis_status(job_id, "running")
                await self._execute_media_batch_blocks(
                    job, BLOCK_ORDER[:3], on_compute_enter=on_compute_enter, stage_analysis=True
                )
            if not self._is_cancelled(job_id):
                token = self._verify_active_lease(job_id)
                if job.get("analysis_status") == "completed":
                    plan = self._seed_analysis_drafts(job_id)
                else:
                    plan = ClipsPlanArtifact.model_validate(self.storage.read_json(job_id, "03_clips_plan.json"))
                if cfg.process_mode == "review":
                    self.repo.update_job_status(job_id, "awaiting_selection", unless_cancelled=True)
                else:
                    limit = plan.target_max_clips or cfg.max_clips or len(plan.clips)
                    try:
                        queue_ids = self.repo.select_clips_for_render(
                            job_id, [clip.clip_id for clip in plan.clips[:limit]],
                            lambda resolution: render_cost(resolution, self.settings),
                            auto=True, lease_token=token,
                        )
                    except InsufficientCreditsError:
                        self.repo.pause_auto_export(job_id)
                    else:
                        if inline:
                            await self._render_exports_inline(job_id, queue_ids, token)
            snapshot = self._broadcast(job_id)
            assert snapshot is not None
            return snapshot
        else:
            start_idx = BLOCK_ORDER.index(start_from) if start_from in BLOCK_ORDER else 0
            await self._execute_media_batch_blocks(
                job, BLOCK_ORDER[start_idx:], on_compute_enter=on_compute_enter
            )

        if not self._is_cancelled(job_id):
            self._verify_active_lease(job_id)
        refreshed = self.repo.get_job(job_id)
        assert refreshed is not None
        self._recompute_job_status(refreshed)
        snapshot = self._broadcast(job_id)
        assert snapshot is not None
        return snapshot

    def _seed_analysis_drafts(self, job_id: str) -> ClipsPlanArtifact:
        plan = ClipsPlanArtifact.model_validate(self.storage.read_json(job_id, "03_clips_plan.json"))
        peaks = []
        if self.storage.exists(job_id, "01_meta.json"):
            meta = self.storage.read_json(job_id, "01_meta.json")
            peaks = meta.get("heatmap_peaks") or []
        drafts = [
            {
                "clip_id": clip.clip_id, "title": clip.title, "hook": clip.hook,
                "reason": clip.reason, "virality_score": clip.virality_score,
                "duration_sec": total_spans_duration(clip.spans),
                "social_caption": clip.social_caption, "hashtags": clip.hashtags,
                "is_heatmap_peak": any(
                    max(span.start, peak["start_time"]) < min(span.end, peak["end_time"])
                    for span in clip.spans for peak in peaks
                ),
            }
            for clip in plan.clips
        ]
        self.repo.seed_analysis_drafts(job_id, drafts, self._verify_active_lease(job_id))
        return plan

    def _build_context(
        self,
        job: dict[str, Any],
        workspace: JobWorkspace,
        *,
        target_clip_id: str | None = None,
        clip_overrides: ClipOverrides | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> BlockContext:
        cfg = JobConfig.model_validate(job.get("job_config") or {})
        saved_overrides = (
            {} if target_clip_id is not None and clip_overrides is not None
            else self._load_saved_clip_overrides(job["job_id"])
        )
        effective_overrides = clip_overrides
        if target_clip_id is not None and effective_overrides is None:
            effective_overrides = saved_overrides.get(target_clip_id)

        ctx_kwargs: dict[str, Any] = {
            "job_id": job["job_id"],
            "source_type": job["source_type"],
            "source_uri": job["source_uri"],
            "title": job["title"],
            "workspace": workspace,
            "min_clip_sec": float(job.get("min_clip_sec") or cfg.min_clip_sec),
            "max_clip_sec": float(job.get("max_clip_sec") or cfg.max_clip_sec),
            "job_config": cfg,
            "target_clip_id": target_clip_id,
            "clip_overrides": effective_overrides,
            "cancel_check": cancel_check or (lambda: self._should_stop_compute(job["job_id"])),
        }
        ctx_fields = getattr(BlockContext, "__dataclass_fields__", {})
        if "attempt_token" in ctx_fields:
            ctx_kwargs["attempt_token"] = self._get_active_lease(job["job_id"])
        if "clip_overrides_by_id" in ctx_fields:
            ctx_kwargs["clip_overrides_by_id"] = saved_overrides
        return BlockContext(**ctx_kwargs)

    def _on_block_post_hooks(
        self, job: dict[str, Any], block_name: str, ctx: BlockContext, duration_ms: int
    ) -> None:
        """Read R2/local JSONs in RAM after block completion for title, telemetry, `job_clips`, and temp purge."""
        job_id = job["job_id"]
        telemetry_patch: dict[str, Any] = {"compute_backend": self.compute.backend_name}

        if block_name == "ingestor":
            self.repo.seal_source(job_id)
        if block_name == "ingestor" and not job.get("title"):
            if self.storage.exists(job_id, "01_meta.json"):
                meta = MetaArtifact.model_validate(
                    self.storage.read_json(job_id, "01_meta.json")
                )
                self.repo.update_job_title(job_id, meta.title)

        if block_name == "transcriber" and self.storage.exists(job_id, "02_transcript.json"):
            try:
                tr = TranscriptArtifact.model_validate(
                    self.storage.read_json(job_id, "02_transcript.json")
                )
                telemetry_patch["stt_provider"] = tr.provider
            except Exception:
                pass

        if block_name == "curator" and self.storage.exists(job_id, "03_clips_plan.json"):
            self._seed_analysis_drafts(job_id)
            try:
                plan = ClipsPlanArtifact.model_validate(
                    self.storage.read_json(job_id, "03_clips_plan.json")
                )
                telemetry_patch["llm_provider"] = plan.provider
                telemetry_patch["llm_model"] = plan.model
            except Exception:
                pass

        if block_name == "renderer":
            self._persist_job_clips_summary(job)
            self.storage.cleanup_temp_artifacts(job_id)

        # Accumulate total compute_duration_sec from persisted block durations
        refreshed = self.repo.get_job(job_id)
        if refreshed is not None:
            total_ms = sum(
                int(b.get("duration_ms") or 0)
                for b in refreshed.get("blocks", [])
            )
            telemetry_patch["compute_duration_sec"] = round(total_ms / 1000.0, 3)

        self.repo.update_job_telemetry(job_id, telemetry_patch)

    def _persist_job_clips_summary(
        self, job: dict[str, Any], *, target_clip_id: str | None = None
    ) -> None:
        job_id = job["job_id"]
        if not self.storage.exists(job_id, "06_render_manifest.json"):
            if target_clip_id is not None:
                raise RuntimeError(
                    f"Render manifest '06_render_manifest.json' missing after rerendering clip '{target_clip_id}'"
                )
            return
        try:
            manifest = RenderManifestArtifact.model_validate(
                self.storage.read_json(job_id, "06_render_manifest.json")
            )
        except Exception as exc:
            if target_clip_id is not None:
                raise RuntimeError(
                    f"Invalid render manifest '06_render_manifest.json' for clip '{target_clip_id}': {exc}"
                ) from exc
            return

        plan_by_id: dict[str, Any] = {}
        if self.storage.exists(job_id, "03_clips_plan.json"):
            try:
                plan = ClipsPlanArtifact.model_validate(
                    self.storage.read_json(job_id, "03_clips_plan.json")
                )
                plan_by_id = {c.clip_id: c for c in plan.clips}
            except Exception:
                plan_by_id = {}

        heatmap_peaks = []
        if self.storage.exists(job_id, "01_meta.json"):
            try:
                meta = MetaArtifact.model_validate(
                    self.storage.read_json(job_id, "01_meta.json")
                )
                heatmap_peaks = list(meta.heatmap_peaks or [])
            except Exception:
                heatmap_peaks = []

        existing_by_id = {
            c["clip_id"]: c for c in self.repo.list_job_clips(job_id=job_id)
        }
        use_r2_keys = self.storage.backend_name == "r2"
        rows: list[dict[str, Any]] = []
        for out in manifest.outputs:
            if target_clip_id is not None and out.clip_id != target_clip_id:
                continue
            cand = plan_by_id.get(out.clip_id)
            existing = existing_by_id.get(out.clip_id) or {}
            video_key = (
                build_object_key(job_id, out.output_path)
                if use_r2_keys
                else out.output_path
            )
            subtitle_key = (
                build_object_key(job_id, out.subtitle_path)
                if use_r2_keys
                else out.subtitle_path
            )
            poster_key: str | None = None
            if out.poster_path:
                poster_key = (
                    build_object_key(job_id, out.poster_path)
                    if use_r2_keys
                    else out.poster_path
                )
            is_heatmap_peak = False
            if cand is not None and heatmap_peaks:
                is_heatmap_peak = any(
                    max(sp.start, pk.start_time) < min(sp.end, pk.end_time)
                    for sp in cand.spans
                    for pk in heatmap_peaks
                )
            row: dict[str, Any] = {
                "clip_id": out.clip_id,
                "title": cand.title if cand else str(existing.get("title") or out.clip_id),
                "hook": cand.hook if cand else str(existing.get("hook") or ""),
                "reason": cand.reason if cand else existing.get("reason"),
                "virality_score": cand.virality_score if cand else int(existing.get("virality_score") or 0),
                "is_heatmap_peak": is_heatmap_peak,
                "duration_sec": out.duration_sec,
                "video_key": video_key,
                "subtitle_key": subtitle_key,
                "poster_key": poster_key,
                "social_caption": cand.social_caption if cand else existing.get("social_caption"),
                "hashtags": cand.hashtags if cand else list(existing.get("hashtags") or []),
                "file_size_bytes": out.file_size_bytes,
                "render_status": "ready",
                "render_error": None,
            }
            if existing.get("created_at"):
                row["created_at"] = existing["created_at"]
            rows.append(row)

        if not rows:
            if target_clip_id is not None:
                raise RuntimeError(
                    f"Render manifest '06_render_manifest.json' missing output entry for clip '{target_clip_id}'"
                )
            return
        lease_token = self._verify_active_lease(job_id)
        for row in rows:
            self.repo.upsert_job_clip(
                job_id, job.get("user_id"), row,
                preserve_rendering_if_queued=True, lease_token=lease_token,
            )

    @asynccontextmanager
    async def _clip_heartbeat(self, item: dict[str, Any]) -> AsyncIterator[Callable[[], bool]]:
        queue_id, token = item["queue_id"], item["lease_token"]
        lost = threading.Event()

        async def beat() -> None:
            while True:
                await asyncio.sleep(self._lease_heartbeat_sec)
                try:
                    renewed = await asyncio.to_thread(
                        self.repo.renew_clip_lease, queue_id, token, self._lease_ttl_sec
                    )
                except Exception:
                    continue
                if not renewed:
                    lost.set()
                    if isinstance(self.compute, StagedSandboxComputeAdapter):
                        await asyncio.to_thread(self.compute.cancel_export, token)
                    return

        task = asyncio.create_task(beat())
        try:
            yield lost.is_set
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    def _hydrate_local_upload(self, ctx: BlockContext, storage: AttemptStorage) -> None:
        if ctx.source_type != "uploaded_media" or isinstance(self.compute, StagedSandboxComputeAdapter):
            return
        name = extract_upload_filename(ctx.source_uri, expected_job_id=ctx.job_id)
        rel = f"uploads/{name}"
        if storage.exists(ctx.job_id, rel):
            storage.fetch_file(ctx.job_id, rel, ctx.workspace.resolve_upload_path(name))

    async def _cleanup_attempt(self, job_id: str, token: str) -> None:
        with suppress(Exception):
            await asyncio.to_thread(self.storage.cleanup_attempt_artifacts, job_id, token)
        if self.storage.backend_name != "local":
            with suppress(Exception):
                self._build_workspace(job_id).cleanup_attempt_dir(token)

    def _prepare_clip_attempt(
        self, ctx: BlockContext, attempt: AttemptStorage, start_block: str
    ) -> tuple[tuple[str, ...], bool]:
        """Project inputs to this clip, rechecking raw reuse after earlier exports have finished."""
        job_id, clip_id = ctx.job_id, ctx.target_clip_id
        assert clip_id and ctx.clip_overrides is not None
        workspace = ctx.workspace
        workspace.ensure_dirs()
        remote = isinstance(self.compute, StagedSandboxComputeAdapter)
        artifacts = self.load_clip_rerender_artifacts(job_id, clip_id)
        if start_block != "clip_fetcher":
            required = self.compute_clip_required_blocks_from_artifacts(
                job_config=ctx.job_config, clip_id=clip_id, new_overrides=ctx.clip_overrides,
                artifacts=artifacts,
            )
            start_index = min(SANDBOX_MEDIA_BATCH_BLOCKS.index(start_block),
                              SANDBOX_MEDIA_BATCH_BLOCKS.index(required[0]))
        else:
            start_index = 0
        blocks = SANDBOX_MEDIA_BATCH_BLOCKS[start_index:]
        for rel in ("01_meta.json", "02_transcript.json", "03_clips_plan.json"):
            if not self.storage.exists(job_id, rel):
                continue
            if rel == "03_clips_plan.json":
                plan = ClipsPlanArtifact.model_validate(self.storage.read_json(job_id, rel))
                plan.clips = [clip for clip in plan.clips if clip.clip_id == clip_id]
                if not plan.clips:
                    raise ClipRecordNotFoundError(f"Clip '{clip_id}' is missing from the source analysis")
                plan.target_max_clips = 1
                workspace.write_json_artifact(rel, plan)
                attempt.write_json(job_id, rel, plan.model_dump())
            elif not remote:
                self.storage.fetch_file(job_id, rel, workspace.resolve_artifact_path(rel))
        if "clip_fetcher" in blocks:
            self._hydrate_local_upload(ctx, attempt)
            if not remote and workspace.has_artifact("01_meta.json"):
                meta = workspace.read_json_artifact("01_meta.json", MetaArtifact)
                if meta.audio_path and self.storage.exists(job_id, meta.audio_path):
                    self.storage.fetch_file(
                        job_id, meta.audio_path, workspace.resolve_artifact_path(meta.audio_path)
                    )

        raw_item = artifacts["raw_item"]
        raw_changed = False
        trim_is_set = ctx.clip_overrides.trim_start_sec is not None or ctx.clip_overrides.trim_end_sec is not None
        if raw_item is not None and (start_index or trim_is_set) and artifacts["raw_exists"]:
            raw = RawClipsArtifact.model_validate(self.storage.read_json(job_id, "04_clips_raw.json"))
            if start_index and artifacts["plan_clip"] is not None:
                spans = apply_clip_trim_overrides(
                    artifacts["plan_clip"].spans, ctx.clip_overrides,
                    source_duration_sec=artifacts["source_duration_sec"],
                )
                raw_changed = raw_item.spans != spans and (
                    len(spans) > 1 or raw_item.trim_start_sec != spans[0].start
                    or raw_item.trim_end_sec != spans[-1].end
                )
                if raw_changed:
                    raw_item = raw_item.model_copy(update={
                        "spans": spans, "trim_start_sec": spans[0].start, "trim_end_sec": spans[-1].end,
                    })
            raw.clips = [raw_item]
            raw.skipped_clips = []
            workspace.write_json_artifact("04_clips_raw.json", raw)
            attempt.write_json(job_id, "04_clips_raw.json", raw.model_dump())
            if not remote:
                self.storage.fetch_file(job_id, raw_item.raw_path, workspace.resolve_artifact_path(raw_item.raw_path))
        if start_index == 2:
            crop = CropPlanArtifact.model_validate(self.storage.read_json(job_id, "04_crop_plan.json"))
            crop.plans = [artifacts["crop_plan_item"]]
            workspace.write_json_artifact("04_crop_plan.json", crop)
            attempt.write_json(job_id, "04_crop_plan.json", crop.model_dump())
        return blocks, raw_changed

    def _publish_clip_export(
        self, item: dict[str, Any], attempt: AttemptStorage, blocks: tuple[str, ...],
        raw_changed: bool, duration_ms: dict[str, int],
    ) -> None:
        job_id, clip_id, queue_id, token = (
            item["job_id"], item["clip_id"], item["queue_id"], item["lease_token"],
        )
        manifests = []
        media_paths: list[tuple[str, bool]] = []
        for block, (rel, field, model) in reversed(EXPORT_MANIFESTS.items()):
            if block not in blocks and not (block == "clip_fetcher" and raw_changed):
                continue
            stage_rel = build_attempt_rel_path(token, rel)
            try:
                incoming = model.model_validate(self.storage.read_json(job_id, stage_rel)).model_dump()
            except FileNotFoundError as exc:
                raise RuntimeError(f"Manifest '{rel}' missing after exporting clip '{clip_id}'") from exc
            except ValueError as exc:
                raise RuntimeError(f"Invalid manifest '{rel}' for clip '{clip_id}': {exc}") from exc
            entry = next((row for row in incoming[field] if row["clip_id"] == clip_id), None)
            if entry is None:
                raise RuntimeError(f"Manifest '{rel}' missing output entry for clip '{clip_id}'")
            manifests.append((rel, field, model, incoming, entry))
            if block == "clip_fetcher" and block in blocks:
                media_paths.append((entry["raw_path"], self.registry.get_active(block).mode != "stub"))
            if block == "renderer":
                output = entry
                media_paths.extend(
                    (entry[key], self.registry.get_active(block).mode != "stub")
                    for key in ("output_path", "subtitle_path", "poster_path") if entry.get(key)
                )

        with self.repo.manifest_lock(job_id, queue_id, token) as (conn, job):
            merged = []
            for rel, field, model, incoming, entry in manifests:
                try:
                    existing = model.model_validate(self.storage.read_json(job_id, rel)).model_dump()
                except FileNotFoundError:
                    existing = incoming
                entries = [row for row in existing[field] if row["clip_id"] != clip_id]
                incoming[field] = sorted([*entries, entry], key=lambda row: row["clip_id"])
                if field == "clips":
                    incoming["skipped_clips"] = [
                        row for row in existing["skipped_clips"] if row["clip_id"] != clip_id
                    ]
                merged.append((rel, model.model_validate(incoming).model_dump()))

            for rel, required in media_paths:
                if required or self.storage.exists(job_id, build_attempt_rel_path(token, rel)):
                    self.storage.publish_attempt_artifact(job_id, token, rel)
            for rel, data in reversed(merged):
                attempt.write_json(job_id, rel, data)
                self.storage.publish_attempt_artifact(job_id, token, rel)
            if output["poster_path"] is None:
                poster = f"output/{clip_id}.jpg"
                if self.storage.exists(job_id, poster):
                    if isinstance(self.storage, LocalStorageAdapter):
                        self._build_workspace(job_id).resolve_artifact_path(poster).unlink(missing_ok=True)
                    elif isinstance(self.storage, R2StorageAdapter):
                        self.storage.s3.delete_object(
                            Bucket=self.storage.bucket_name, Key=build_object_key(job_id, poster)
                        )
                        self.storage.update_artifact_cache(
                            job_id, [rel for rel in self.storage.list_files(job_id) if rel != poster],
                            replace=True,
                        )

            def media_key(rel: str | None) -> str | None:
                return build_object_key(job_id, rel) if rel and self.storage.backend_name == "r2" else rel

            self.repo.finish_clip_export_in_tx(conn, job, item, output={
                "video_key": media_key(output["output_path"]),
                "subtitle_key": media_key(output["subtitle_path"]),
                "poster_key": media_key(output["poster_path"]),
                "file_size_bytes": output["file_size_bytes"], "duration_sec": output["duration_sec"],
            })
            for block in blocks:
                adapter = self.registry.get_active(block)
                conn.execute(
                    """UPDATE job_blocks SET status = 'completed', adapter_name = %s, mode = %s,
                           output_artifact = %s, duration_ms = %s, error_message = NULL, updated_at = %s
                       WHERE job_id = %s AND block_name = %s""",
                    (adapter.adapter_name, adapter.mode, adapter.output_artifact, duration_ms.get(block),
                     job["updated_at"], job_id, block),
                )

    async def _run_clip_export(
        self, item: dict[str, Any], *, on_compute_enter: Callable[[], None] | None = None
    ) -> None:
        job_id, clip_id, queue_id, token = (
            item["job_id"], item["clip_id"], item["queue_id"], item["lease_token"],
        )
        attempt = AttemptStorage(self.storage, token)
        workspace = JobWorkspace(self._build_workspace(job_id).attempt_dir(token) / "workspace", job_id)
        async with self._clip_heartbeat(item) as lease_lost:
            try:
                job = self.repo.get_job(job_id)
                if job is None or not self.repo.verify_queue_lease(queue_id, token):
                    return
                frozen = self.repo.get_export_inputs(item["export_id"])
                overrides = ClipOverrides.model_validate(frozen["overrides"])
                overrides.output_resolution = frozen["output_resolution"]
                def should_stop() -> bool:
                    return lease_lost() or not self.repo.verify_queue_lease(queue_id, token)

                ctx = self._build_context(
                    job, workspace, target_clip_id=clip_id, clip_overrides=overrides, cancel_check=should_stop,
                )
                ctx.job_config.selected_clip_ids = [clip_id]
                if frozen["billing_key"]:
                    ctx.billing_keys[clip_id] = frozen["billing_key"]
                self._broadcast(job_id)
                blocks, raw_changed = await drain_on_cancel(asyncio.to_thread(
                    self._prepare_clip_attempt, ctx, attempt, frozen["start_block"]
                ))
                if frozen["start_block"] != blocks[0]:
                    with self.repo.manifest_lock(job_id, queue_id, token) as (conn, _job):
                        conn.execute(
                            "UPDATE clip_exports SET start_block = %s WHERE export_id = %s",
                            (blocks[0], item["export_id"]),
                        )
                started: dict[str, float] = {}
                durations: dict[str, int] = {}

                def begin(block: str) -> None:
                    if should_stop():
                        raise JobLeaseLostError(f"Lost active export lease for queue item '{queue_id}'")
                    started[block] = time.monotonic()

                def end(block: str) -> None:
                    durations[block] = round((time.monotonic() - started[block]) * 1000)

                if on_compute_enter is not None:
                    on_compute_enter()
                await drain_on_cancel(self.compute.execute_media_batch(
                    blocks, ctx, self.registry, attempt,
                    on_block_start=begin, on_block_complete=end,
                    cancel_check=should_stop,
                ))
                await drain_on_cancel(asyncio.to_thread(
                    self._publish_clip_export, item, attempt, blocks, raw_changed, durations
                ))
            except JobLeaseLostError:
                return
            except (Exception, asyncio.CancelledError) as exc:
                cancelled = isinstance(exc, asyncio.CancelledError)
                message = "Export interrupted" if cancelled else str(exc)
                with suppress(JobLeaseLostError):
                    with self.repo.manifest_lock(job_id, queue_id, token) as (conn, job):
                        self.repo.finish_clip_export_in_tx(
                            conn, job, item, error=message, error_code=classify_error(message)[0],
                            cancelled=cancelled,
                        )
                if cancelled:
                    raise
            finally:
                await self._cleanup_attempt(job_id, token)
                self._broadcast(job_id)

    async def _run_single_clip_rerender(
        self,
        job_id: str,
        clip_id: str,
        start_block: str,
        *,
        queue_id: str,
        resolution: OutputResolution | None = None,
        on_compute_enter: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """Run minimal downstream blocks for one clip while keeping `jobs.status == 'completed'`."""
        block_map: dict[str, tuple[str, ...]] = {
            "clip_fetcher": ("clip_fetcher", "reframer", "renderer"),
            "reframer": ("reframer", "renderer"),
            "renderer": ("renderer",),
        }
        if start_block not in block_map:
            raise UnknownBlockError(f"Unsupported clip rerender start block: {start_block}")

        job = self.repo.get_job(job_id)
        if job is None:
            raise JobNotFoundError(f"Job not found: {job_id}")

        clip_row = self.repo.get_job_clip(job_id, clip_id)
        overrides = ClipOverrides.model_validate((clip_row or {}).get("overrides") or {})
        if resolution is not None:
            overrides.output_resolution = resolution
        self.repo.update_job_clip_render_state(
            job_id, clip_id, render_status="rendering", render_error=None
        )
        self._broadcast(job_id)

        workspace = self._build_workspace(job_id)
        ctx = self._build_context(
            job, workspace, target_clip_id=clip_id, clip_overrides=overrides
        )
        key = next((key for key, scope in job.get("billing_pending", {}).items() if scope == queue_id), None)
        if key is not None:
            ctx.billing_keys[clip_id] = key
        block_names = block_map[start_block]
        try:
            if on_compute_enter is not None:
                on_compute_enter()
            await drain_on_cancel(self.compute.execute_media_batch(
                block_names,
                ctx,
                self.registry,
                self.storage,
                cancel_check=lambda: self._should_stop_compute(job_id),
            ))
            if self._is_cancelled(job_id):
                return job
            self._verify_active_lease(job_id)
            self._persist_job_clips_summary(job, target_clip_id=clip_id)
            if key is not None:
                self.repo.settle_billing(job_id, {queue_id}, {key})
            self.storage.cleanup_temp_artifacts(job_id, preserve_raw_clips=True)
            snapshot = self._broadcast(job_id)
            assert snapshot is not None
            return snapshot
        except JobLeaseLostError:
            raise
        except (Exception, asyncio.CancelledError) as exc:
            if self._is_lease_lost(job_id):
                raise JobLeaseLostError(f"Lost active lease for job '{job_id}'") from exc
            self._settle_charges(job_id, {queue_id})
            if self._is_cancelled(job_id):
                raise
            self.repo.update_job_clip_render_state(
                job_id, clip_id, render_status="failed", render_error=str(exc),
                preserve_rendering_if_queued=True,
            )
            self._broadcast(job_id)
            raise

    async def _execute_single_block(
        self,
        job: dict[str, Any],
        block_name: str,
        *,
        on_compute_enter: Callable[[], None] | None = None,
    ) -> None:
        job_id = job["job_id"]
        adapter = self.registry.get_active(block_name)
        self._check_block_prerequisites(job_id, block_name)
        workspace = self._build_workspace(job_id)
        ctx = self._build_context(job, workspace)
        started_at: dict[str, float] = {}

        def on_start(b_name: str) -> None:
            if self._is_cancelled(job_id):
                raise JobCancelledError("Job was cancelled")
            self._verify_active_lease(job_id)
            started_at[b_name] = time.monotonic()
            a = self.registry.get_active(b_name)
            self.repo.update_job_status(job_id, "running", unless_cancelled=True)
            if b_name in BLOCK_ORDER[:3]:
                self.repo.update_analysis_status(job_id, "running")
            self._before_block(job, ctx, b_name)
            self.repo.update_block_state(
                job_id=job_id,
                block_name=b_name,
                status="running",
                adapter_name=a.adapter_name,
                mode=a.mode,
                output_artifact=a.output_artifact,
                error_message=None,
            )
            self._broadcast(job_id)

        def on_complete(b_name: str) -> None:
            if self._is_cancelled(job_id):
                return
            self._verify_active_lease(job_id)
            dur_ms = int(round((time.monotonic() - started_at.get(b_name, time.monotonic())) * 1000))
            a = self.registry.get_active(b_name)
            self.repo.update_block_state(
                job_id=job_id,
                block_name=b_name,
                status="completed",
                adapter_name=a.adapter_name,
                mode=a.mode,
                output_artifact=a.output_artifact,
                duration_ms=dur_ms,
                error_message=None,
            )
            self._after_block(job, ctx, b_name)
            self._on_block_post_hooks(job, b_name, ctx, dur_ms)
            self._broadcast(job_id)

        try:
            if on_compute_enter is not None:
                on_compute_enter()
            await drain_on_cancel(self.compute.execute_block(
                block_name,
                ctx,
                self.registry,
                self.storage,
                on_block_start=on_start,
                on_block_complete=on_complete,
            ))
        except JobLeaseLostError:
            raise
        except (Exception, asyncio.CancelledError) as exc:
            if self._is_lease_lost(job_id):
                raise JobLeaseLostError(f"Lost active lease for job '{job_id}'") from exc
            self._settle_charges(job_id, {"analysis", "render"})
            is_cancelled = self._is_cancelled(job_id) or isinstance(
                exc, (JobCancelledError, IngestCancelledError, asyncio.CancelledError)
            )
            status_val = "cancelled" if is_cancelled else "failed"
            self.repo.update_block_state(
                job_id=job_id,
                block_name=block_name,
                status=status_val,
                adapter_name=adapter.adapter_name,
                mode=adapter.mode,
                output_artifact=adapter.output_artifact,
                error_message="Cancelled by user" if is_cancelled else str(exc),
            )
            self.repo.update_analysis_status(job_id, status_val)
            self.repo.update_job_status(job_id, status_val, unless_cancelled=True)
            self._broadcast(job_id)
            if is_cancelled and not isinstance(exc, asyncio.CancelledError):
                return
            raise

    async def _execute_media_batch_blocks(
        self,
        job: dict[str, Any],
        block_names: tuple[str, ...],
        *,
        on_compute_enter: Callable[[], None] | None = None,
        stage_analysis: bool = False,
        target_clip_id: str | None = None,
        clip_overrides: ClipOverrides | None = None,
    ) -> None:
        job_id = job["job_id"]
        workspace = self._build_workspace(job_id)
        token = self._get_active_lease(job_id) if stage_analysis else None
        attempt = AttemptStorage(self.storage, token, analysis=True) if token else None
        if attempt is not None:
            workspace = JobWorkspace(workspace.attempt_dir(token) / "workspace", job_id)
            workspace.ensure_dirs()
        ctx = self._build_context(
            job, workspace, target_clip_id=target_clip_id, clip_overrides=clip_overrides
        )
        current_block = block_names[0]
        started_at: dict[str, float] = {}

        def on_start(b_name: str) -> None:
            nonlocal current_block
            if self._is_cancelled(job_id):
                raise JobCancelledError("Job was cancelled")
            self._verify_active_lease(job_id)
            current_block = b_name
            started_at[b_name] = time.monotonic()
            a = self.registry.get_active(b_name)
            self.repo.update_job_status(job_id, "running", unless_cancelled=True)
            self._before_block(job, ctx, b_name)
            self.repo.update_block_state(
                job_id=job_id,
                block_name=b_name,
                status="running",
                adapter_name=a.adapter_name,
                mode=a.mode,
                output_artifact=a.output_artifact,
                error_message=None,
            )
            self._broadcast(job_id)

        def on_complete(b_name: str) -> None:
            if self._is_cancelled(job_id):
                return
            self._verify_active_lease(job_id)
            if attempt is not None:
                with self.repo.locked_job(job_id) as (conn, _job):
                    if not self.repo._verify_job_lease_in_tx(conn, job_id, attempt.token):
                        raise JobLeaseLostError(f"Lost analysis lease for job '{job_id}'")
                    artifacts = sorted(attempt.staged_files, key=lambda rel: (rel.endswith(".json"), rel))
                    for rel in artifacts:
                        self.storage.publish_attempt_artifact(job_id, attempt.token, rel)
                    attempt.staged_files.clear()
            dur_ms = int(round((time.monotonic() - started_at.get(b_name, time.monotonic())) * 1000))
            a = self.registry.get_active(b_name)
            self.repo.update_block_state(
                job_id=job_id,
                block_name=b_name,
                status="completed",
                adapter_name=a.adapter_name,
                mode=a.mode,
                output_artifact=a.output_artifact,
                duration_ms=dur_ms,
                error_message=None,
            )
            self._after_block(job, ctx, b_name)
            self._on_block_post_hooks(job, b_name, ctx, dur_ms)
            self._broadcast(job_id)

        try:
            if attempt is not None:
                self._hydrate_local_upload(ctx, attempt)
            if on_compute_enter is not None:
                on_compute_enter()
            await drain_on_cancel(self.compute.execute_media_batch(
                block_names,
                ctx,
                self.registry,
                attempt or self.storage,
                on_block_start=on_start,
                on_block_complete=on_complete,
                cancel_check=lambda: self._should_stop_compute(job_id),
            ))
        except JobLeaseLostError:
            raise
        except (Exception, asyncio.CancelledError) as exc:
            if self._is_lease_lost(job_id):
                raise JobLeaseLostError(f"Lost active lease for job '{job_id}'") from exc
            self._settle_charges(job_id, {"analysis", "render"})
            a = self.registry.get_active(current_block)
            is_cancelled = self._is_cancelled(job_id) or isinstance(
                exc, (JobCancelledError, IngestCancelledError, asyncio.CancelledError)
            )
            status_val = "cancelled" if is_cancelled else "failed"
            self.repo.update_block_state(
                job_id=job_id,
                block_name=current_block,
                status=status_val,
                adapter_name=a.adapter_name,
                mode=a.mode,
                output_artifact=a.output_artifact,
                error_message="Cancelled by user" if is_cancelled else str(exc),
            )
            self.repo.update_analysis_status(job_id, status_val)
            self.repo.update_job_status(job_id, status_val, unless_cancelled=True)
            self._broadcast(job_id)
            if is_cancelled and not isinstance(exc, asyncio.CancelledError):
                return
            raise
        finally:
            if attempt is not None:
                await self._cleanup_attempt(job_id, attempt.token)

    def _confirm_clip_selection(
        self, job_id: str, selected_clip_ids: list[str], *, lease_token: str | None = None
    ) -> list[str]:
        job = self.repo.get_job(job_id)
        if job is None:
            raise JobNotFoundError(f"Job not found: {job_id}")
        if job["status"] not in ("awaiting_selection", "failed"):
            raise JobStateConflictError("Job is not awaiting clip selection")
        try:
            plan = ClipsPlanArtifact.model_validate(self.storage.read_json(job_id, "03_clips_plan.json"))
        except FileNotFoundError as exc:
            raise ValueError("Clip selection requires 03_clips_plan.json") from exc
        valid_ids = {clip.clip_id for clip in plan.clips}
        chosen = list(dict.fromkeys(cid for cid in selected_clip_ids if cid in valid_ids))
        if not chosen:
            raise ValueError("selected_clip_ids did not match any curated clip_id")
        if not valid_ids.issubset(clip["clip_id"] for clip in job["clips"]):
            self._seed_analysis_drafts(job_id)
        return self.repo.select_clips_for_render(
            job_id, chosen, lambda resolution: render_cost(resolution, self.settings),
            lease_token=lease_token,
        )

    def select_clips_and_prepare(
        self, job_id: str, selected_clip_ids: list[str], *, enqueue: bool, user_id: str | None = None
    ) -> dict[str, Any]:
        with self.job_activity(job_id, user_id=user_id) as job:
            self._enforce_user_active_limit(job)
            self._confirm_clip_selection(job_id, selected_clip_ids)
            snapshot = self._broadcast(job_id)
            assert snapshot is not None
            if enqueue:
                self._ensure_dispatcher_awake()
            return snapshot

    async def _render_exports_inline(
        self, job_id: str, queue_ids: list[str], parent_lease: str | None
    ) -> None:
        for queue_id in queue_ids:
            if self._is_cancelled(job_id):
                return
            item = self.repo.claim_next_queue_item(
                queue_id=queue_id, parent_lease=parent_lease, lease_ttl_sec=self._lease_ttl_sec,
            )
            if item is None:
                if self._is_cancelled(job_id):
                    return
                raise JobLeaseLostError(f"Cannot claim synchronous export '{queue_id}'")
            await self._process_queue_item(item)

    async def render_selected_clips(
        self, job_id: str, selected_clip_ids: list[str], *, user_id: str | None = None
    ) -> dict[str, Any]:
        if self.is_busy:
            raise WorkerBusyError("Worker is currently busy running another block")
        try:
            async with self._lock:
                with self.job_activity(job_id, user_id=user_id):
                    lease_token = self._acquire_sync_lease(job_id, user_id=user_id)
                    try:
                        async with self._lease_heartbeat(job_id, lease_token):
                            queue_ids = self._confirm_clip_selection(
                                job_id, selected_clip_ids, lease_token=lease_token
                            )
                            await self._render_exports_inline(job_id, queue_ids, lease_token)
                            snapshot = self._broadcast(job_id)
                            assert snapshot is not None
                            return snapshot
                    finally:
                        if lease_token is not None:
                            self.repo.release_job_lease(job_id, lease_token)
        finally:
            self._ensure_dispatcher_awake()

    def _recompute_job_status(self, job: dict[str, Any]) -> None:
        if job.get("status") in ("cancelled", "awaiting_selection"):
            return
        statuses = [b["status"] for b in job["blocks"]]
        if any(s == "cancelled" for s in statuses):
            new_status = "cancelled"
        elif any(s == "failed" for s in statuses):
            new_status = "failed"
        elif all(s == "completed" for s in statuses):
            new_status = "completed"
        elif any(s in ("completed", "running") for s in statuses):
            new_status = "in_progress"
        else:
            new_status = "created"
        self.repo.update_job_status(job["job_id"], new_status, unless_cancelled=True)



if __name__ == "__main__":
    run_sandbox_attempt()
