"""Hybrid Control-Plane JobRunner: transactional queue, SSE pub/sub, Review Mode, and zero-disk R2/E2B routing."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, Callable

from app.blocks.base import BlockContext, BlockRegistry, MissingPrerequisiteError
from app.blocks.ingestor import JobCancelledError
from app.compute.adapter import (
    ComputeAdapter,
    LocalComputeAdapter,
    SANDBOX_MEDIA_BATCH_BLOCKS,
)
from app.contracts.errors import enrich_error_fields
from app.contracts.schemas import (
    BLOCK_ORDER,
    ClipOverrides,
    ClipsPlanArtifact,
    CropPlanArtifact,
    JobConfig,
    MetaArtifact,
    RawClipsArtifact,
    RenderManifestArtifact,
    TranscriptArtifact,
    apply_clip_trim_overrides,
)
from app.contracts.workspace import JobWorkspace
from app.storage.adapter import LocalStorageAdapter, StorageAdapter, build_object_key
from app.storage.db import JobRecordNotFoundError, JobRepository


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
    ) -> None:
        self.repo = repo
        self.registry = registry
        self.jobs_dir = Path(jobs_dir)
        self.storage = storage or LocalStorageAdapter(self.jobs_dir)
        self.compute = compute or LocalComputeAdapter(max_concurrent=1)
        self._stale_after_sec = max(60, int(stale_after_sec))
        self._lock = asyncio.Lock()
        self._reserved_slots: int = 0
        self._pending_compute_slots: int = 0
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}
        self._dispatcher_task: asyncio.Task[None] | None = None
        self._active_tasks: set[asyncio.Task[Any]] = set()
        self._live_job_counts: dict[str, int] = {}

    def _mark_job_live(self, job_id: str) -> None:
        self._live_job_counts[job_id] = self._live_job_counts.get(job_id, 0) + 1

    def _unmark_job_live(self, job_id: str) -> None:
        remaining = self._live_job_counts.get(job_id, 0) - 1
        if remaining <= 0:
            self._live_job_counts.pop(job_id, None)
        else:
            self._live_job_counts[job_id] = remaining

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
            exclude_job_ids=frozenset(self._live_job_counts.keys()),
            reason=reason,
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
        return enriched

    def subscribe(self, job_id: str) -> asyncio.Queue[dict[str, Any]]:
        """Register an SSE subscriber queue for `job_id`."""
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers.setdefault(job_id, set()).add(q)
        return q

    def unsubscribe(self, job_id: str, q: asyncio.Queue[dict[str, Any]]) -> None:
        subs = self._subscribers.get(job_id)
        if subs:
            subs.discard(q)
            if not subs:
                self._subscribers.pop(job_id, None)

    def _broadcast(self, job_id: str) -> dict[str, Any] | None:
        job = self.repo.get_job(job_id)
        if job is None:
            return None
        snapshot = self.enrich_job(job)
        for q in list(self._subscribers.get(job_id, ())):
            try:
                q.put_nowait(snapshot)
            except asyncio.QueueFull:
                pass
        return snapshot

    def startup_recover(self) -> int:
        """Reset any orphaned `running` jobs/blocks from a previous server crash."""
        return self.repo.recover_orphaned_jobs("Interrupted by server restart")

    def enqueue(self, job_id: str, action: str = "run_all") -> dict[str, Any]:
        """Enqueue a job for asynchronous background execution and broadcast its `queued` state."""
        job = self.repo.get_job(job_id)
        if job is None:
            raise JobNotFoundError(f"Job not found: {job_id}")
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

    def enqueue_clip_rerender(
        self, job_id: str, clip_id: str, start_block: str
    ) -> dict[str, Any]:
        """Enqueue a non-destructive single-clip re-render without mutating `jobs.status`."""
        if start_block not in ("clip_fetcher", "reframer", "renderer"):
            raise UnknownBlockError(f"Unsupported clip rerender start block: {start_block}")
        job = self.repo.get_job(job_id)
        if job is None:
            raise JobNotFoundError(f"Job not found: {job_id}")
        try:
            self.repo.enqueue_job(
                job_id,
                action=f"rerender_clip:{clip_id}:{start_block}",
                preserve_job_status=True,
            )
        except JobRecordNotFoundError as exc:
            raise JobNotFoundError(str(exc)) from exc
        snapshot = self._broadcast(job_id)
        if snapshot is None:
            raise JobNotFoundError(f"Job not found: {job_id}")
        self._ensure_dispatcher_awake()
        return snapshot

    def request_clip_rerender(
        self,
        job_id: str,
        clip_id: str,
        prepare_rerender: Callable[[dict[str, Any], dict[str, Any]], tuple[dict[str, Any], str]],
    ) -> dict[str, Any]:
        """Atomically update and enqueue a clip, then publish the committed state."""
        try:
            self.repo.enqueue_clip_rerender_atomic(job_id, clip_id, prepare_rerender)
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
        if self.storage.exists(job_id, "01_meta.json"):
            try:
                meta = MetaArtifact.model_validate(self.storage.read_json(job_id, "01_meta.json"))
                source_duration_sec = float(meta.duration_sec or 0.0)
            except Exception:
                source_duration_sec = 0.0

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
        if not artifacts["raw_exists"]:
            return ["clip_fetcher", "reframer", "renderer"]

        cfg = JobConfig.model_validate(job_config)
        source_duration_sec = artifacts["source_duration_sec"]
        cand = artifacts["plan_clip"]
        raw_item = artifacts["raw_item"]
        if raw_item is None:
            return ["clip_fetcher", "reframer", "renderer"]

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

        return ["renderer"]

    def cancel(self, job_id: str) -> dict[str, Any]:
        """Cancel a queued, running, or awaiting_selection job in PostgreSQL and kill live compute."""
        job = self.repo.get_job(job_id)
        if job is None:
            raise JobNotFoundError(f"Job not found: {job_id}")
        updated = self.repo.cancel_job(job_id)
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
            dispatched += 1
        return dispatched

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
        self._mark_job_live(job_id)
        try:
            if self._is_cancelled(job_id):
                self.repo.complete_queue_item(queue_id, status="cancelled")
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
                    job_id, clip_id, start_block, on_compute_enter=on_compute_enter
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
                self.repo.complete_queue_item(queue_id, status="cancelled")
            else:
                self.repo.complete_queue_item(queue_id, status="completed")
        except asyncio.CancelledError:
            self.repo.complete_queue_item(queue_id, status="cancelled")
            raise
        except Exception as exc:
            if self._is_cancelled(job_id) or isinstance(exc, JobCancelledError):
                self.repo.complete_queue_item(queue_id, status="cancelled")
            else:
                self.repo.complete_queue_item(
                    queue_id, status="failed", error_message=str(exc)
                )
                if not action.startswith("rerender_clip:"):
                    if action.startswith("run_block:"):
                        self._fail_queued_block(job_id, action.split(":", 1)[1], str(exc))
                    job = self.repo.get_job(job_id)
                    if job is not None and job.get("status") in ("queued", "running"):
                        self.repo.update_job_status(job_id, "failed")
        finally:
            self._unmark_job_live(job_id)
            if on_slot_release is not None:
                on_slot_release()
            self._broadcast(job_id)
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

    async def run_block(self, job_id: str, block_name: str) -> dict[str, Any]:
        """Run a single block synchronously under the worker lock."""
        if block_name not in BLOCK_ORDER:
            raise UnknownBlockError(f"Unknown block: {block_name}")

        job = self.repo.get_job(job_id)
        if job is None:
            raise JobNotFoundError(f"Job not found: {job_id}")
        self._enforce_user_active_limit(job)

        if self.is_busy:
            raise WorkerBusyError("Worker is currently busy running another block")

        try:
            async with self._lock:
                self._mark_job_live(job_id)
                try:
                    return await self._run_block_internal(job_id, block_name)
                finally:
                    self._unmark_job_live(job_id)
        finally:
            self._ensure_dispatcher_awake()

    async def run_all(
        self, job_id: str, *, start_from: str = "ingestor"
    ) -> dict[str, Any]:
        """Run all 6 Lego blocks synchronously under the worker lock (honoring Review Mode)."""
        job = self.repo.get_job(job_id)
        if job is None:
            raise JobNotFoundError(f"Job not found: {job_id}")
        self._enforce_user_active_limit(job)

        if self.is_busy:
            raise WorkerBusyError("Worker is currently busy running another block")

        try:
            async with self._lock:
                self._mark_job_live(job_id)
                try:
                    return await self._run_pipeline_internal(job_id, start_from=start_from)
                finally:
                    self._unmark_job_live(job_id)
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
        await self._execute_single_block(job, block_name, on_compute_enter=on_compute_enter)
        refreshed = self.repo.get_job(job_id)
        assert refreshed is not None
        self._recompute_job_status(refreshed)
        snapshot = self._broadcast(job_id)
        assert snapshot is not None
        return snapshot

    async def _run_pipeline_internal(
        self,
        job_id: str,
        *,
        start_from: str = "ingestor",
        on_compute_enter: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        job = self.repo.get_job(job_id)
        if job is None:
            raise JobNotFoundError(f"Job not found: {job_id}")

        cfg = JobConfig.model_validate(job.get("job_config") or {})
        self.repo.update_job_status(job_id, "running")
        self.repo.update_job_telemetry(
            job_id, {"compute_backend": self.compute.backend_name}
        )
        self._broadcast(job_id)

        if start_from == "clip_fetcher":
            await self._execute_media_batch_blocks(
                job, SANDBOX_MEDIA_BATCH_BLOCKS, on_compute_enter=on_compute_enter
            )
        elif start_from == "ingestor" and cfg.process_mode == "review":
            # Review Mode: execute Blocks 1..3 in 1 session, then release sandbox & pause
            await self._execute_media_batch_blocks(
                job, ("ingestor", "transcriber", "curator"), on_compute_enter=on_compute_enter
            )
            if not self._is_cancelled(job_id):
                self.repo.update_job_status(job_id, "awaiting_selection")
                snapshot = self._broadcast(job_id)
                assert snapshot is not None
                return snapshot
        elif start_from == "ingestor":
            # Auto Mode: 1 Job = 1 VM Sandbox across all 6 blocks
            await self._execute_media_batch_blocks(
                job, BLOCK_ORDER, on_compute_enter=on_compute_enter
            )
        else:
            start_idx = BLOCK_ORDER.index(start_from) if start_from in BLOCK_ORDER else 0
            await self._execute_media_batch_blocks(
                job, BLOCK_ORDER[start_idx:], on_compute_enter=on_compute_enter
            )

        refreshed = self.repo.get_job(job_id)
        assert refreshed is not None
        self._recompute_job_status(refreshed)
        snapshot = self._broadcast(job_id)
        assert snapshot is not None
        return snapshot

    def _build_context(
        self,
        job: dict[str, Any],
        workspace: JobWorkspace,
        *,
        target_clip_id: str | None = None,
        clip_overrides: ClipOverrides | None = None,
    ) -> BlockContext:
        cfg = JobConfig.model_validate(job.get("job_config") or {})
        return BlockContext(
            job_id=job["job_id"],
            source_type=job["source_type"],
            source_uri=job["source_uri"],
            title=job["title"],
            workspace=workspace,
            min_clip_sec=float(job.get("min_clip_sec") or cfg.min_clip_sec),
            max_clip_sec=float(job.get("max_clip_sec") or cfg.max_clip_sec),
            job_config=cfg,
            target_clip_id=target_clip_id,
            clip_overrides=clip_overrides,
            cancel_check=lambda: self._is_cancelled(job["job_id"]),
        )

    def _on_block_post_hooks(
        self, job: dict[str, Any], block_name: str, ctx: BlockContext, duration_ms: int
    ) -> None:
        """Read R2/local JSONs in RAM after block completion for title, telemetry, `job_clips`, and temp purge."""
        job_id = job["job_id"]
        telemetry_patch: dict[str, Any] = {"compute_backend": self.compute.backend_name}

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
            if target_clip_id is None:
                row["overrides"] = existing.get("overrides") or {}
            if existing.get("created_at"):
                row["created_at"] = existing["created_at"]
            rows.append(row)

        if not rows:
            if target_clip_id is not None:
                raise RuntimeError(
                    f"Render manifest '06_render_manifest.json' missing output entry for clip '{target_clip_id}'"
                )
            return
        if target_clip_id is not None:
            for row in rows:
                self.repo.upsert_job_clip(
                    job_id, job.get("user_id"), row, preserve_rendering_if_queued=True
                )
        else:
            self.repo.save_job_clips(job_id, job.get("user_id"), rows)

    async def _run_single_clip_rerender(
        self,
        job_id: str,
        clip_id: str,
        start_block: str,
        *,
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
        self.repo.update_job_clip_render_state(
            job_id, clip_id, render_status="rendering", render_error=None
        )
        self._broadcast(job_id)

        workspace = self._build_workspace(job_id)
        ctx = self._build_context(
            job, workspace, target_clip_id=clip_id, clip_overrides=overrides
        )
        block_names = block_map[start_block]
        try:
            if on_compute_enter is not None:
                on_compute_enter()
            await self.compute.execute_media_batch(
                block_names,
                ctx,
                self.registry,
                self.storage,
                cancel_check=lambda: self._is_cancelled(job_id),
            )
            self._persist_job_clips_summary(job, target_clip_id=clip_id)
            self.storage.cleanup_temp_artifacts(job_id, preserve_raw_clips=True)
            snapshot = self._broadcast(job_id)
            assert snapshot is not None
            return snapshot
        except Exception as exc:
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
                return
            started_at[b_name] = time.monotonic()
            a = self.registry.get_active(b_name)
            self.repo.update_job_status(job_id, "running")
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
            self._on_block_post_hooks(job, b_name, ctx, dur_ms)
            self._broadcast(job_id)

        try:
            if on_compute_enter is not None:
                on_compute_enter()
            await self.compute.execute_block(
                block_name,
                ctx,
                self.registry,
                self.storage,
                on_block_start=on_start,
                on_block_complete=on_complete,
            )
        except Exception as exc:
            is_cancelled = self._is_cancelled(job_id) or isinstance(exc, JobCancelledError)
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
            self.repo.update_job_status(job_id, status_val)
            self._broadcast(job_id)
            if is_cancelled:
                return
            raise

    async def _execute_media_batch_blocks(
        self,
        job: dict[str, Any],
        block_names: tuple[str, ...],
        *,
        on_compute_enter: Callable[[], None] | None = None,
    ) -> None:
        job_id = job["job_id"]
        workspace = self._build_workspace(job_id)
        ctx = self._build_context(job, workspace)
        current_block = block_names[0]
        started_at: dict[str, float] = {}

        def on_start(b_name: str) -> None:
            nonlocal current_block
            if self._is_cancelled(job_id):
                return
            current_block = b_name
            started_at[b_name] = time.monotonic()
            a = self.registry.get_active(b_name)
            self.repo.update_job_status(job_id, "running")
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
            self._on_block_post_hooks(job, b_name, ctx, dur_ms)
            self._broadcast(job_id)

        try:
            if on_compute_enter is not None:
                on_compute_enter()
            await self.compute.execute_media_batch(
                block_names,
                ctx,
                self.registry,
                self.storage,
                on_block_start=on_start,
                on_block_complete=on_complete,
                cancel_check=lambda: self._is_cancelled(job_id),
            )
        except Exception as exc:
            a = self.registry.get_active(current_block)
            is_cancelled = self._is_cancelled(job_id) or isinstance(exc, JobCancelledError)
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
            self.repo.update_job_status(job_id, status_val)
            self._broadcast(job_id)
            if is_cancelled:
                return
            raise

    def select_clips_and_prepare(
        self, job_id: str, selected_clip_ids: list[str]
    ) -> dict[str, Any]:
        """Update `job_config.selected_clip_ids` for a job in `awaiting_selection` Review Mode."""
        job = self.repo.get_job(job_id)
        if job is None:
            raise JobNotFoundError(f"Job not found: {job_id}")
        if self.storage.exists(job_id, "03_clips_plan.json"):
            plan = ClipsPlanArtifact.model_validate(
                self.storage.read_json(job_id, "03_clips_plan.json")
            )
            valid_ids = {c.clip_id for c in plan.clips}
            chosen = [cid for cid in selected_clip_ids if cid in valid_ids]
            if not chosen:
                raise ValueError("selected_clip_ids did not match any curated clip_id")
        else:
            chosen = list(selected_clip_ids)

        cfg = JobConfig.model_validate(job.get("job_config") or {})
        cfg.selected_clip_ids = chosen
        updated = self.repo.update_job_config(job_id, cfg)
        assert updated is not None
        return self.enrich_job(updated)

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
        self.repo.update_job_status(job["job_id"], new_status)
