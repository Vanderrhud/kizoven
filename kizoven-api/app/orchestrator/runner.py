"""Hybrid Control-Plane JobRunner: transactional queue, SSE pub/sub, Review Mode, and zero-disk R2/E2B routing."""

from __future__ import annotations

import asyncio
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from app.billing.errors import InsufficientCreditsError
from app.billing.pricing import analysis_cost, render_cost, rerender_cost
from app.billing.store import BillingStore, Connection
from app.blocks.base import BlockContext, BlockRegistry, MissingPrerequisiteError
from app.blocks.ingestor import JobCancelledError as IngestCancelledError
from app.compute.adapter import (
    ComputeAdapter,
    LocalComputeAdapter,
    SANDBOX_MEDIA_BATCH_BLOCKS,
    drain_on_cancel,
)
from app.config import Settings
from app.contracts.errors import enrich_error_fields
from app.contracts.schemas import (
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
)
from app.contracts.workspace import JobWorkspace
from app.storage.adapter import LocalStorageAdapter, StorageAdapter, build_object_key
from app.storage.db import JobRecordNotFoundError, JobRepository, JobStateConflictError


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
    ) -> None:
        self.repo = repo
        self.billing = billing
        if billing is not None:
            self.repo.billing = billing
        self.settings = settings
        self.registry = registry
        self.jobs_dir = Path(jobs_dir)
        self.storage = storage or LocalStorageAdapter(self.jobs_dir)
        self.compute = compute or LocalComputeAdapter(max_concurrent=1)
        self._stale_after_sec = max(60, int(stale_after_sec))
        self._lock = asyncio.Lock()
        self._reserved_slots: int = 0
        self._pending_compute_slots: int = 0
        self._subscribers: dict[str, dict[asyncio.Queue[dict[str, Any]], asyncio.AbstractEventLoop]] = {}
        self._subscribers_lock = threading.Lock()
        self._dispatcher_task: asyncio.Task[None] | None = None
        self._active_tasks: set[asyncio.Task[Any]] = set()
        self._live_job_counts: dict[str, int] = {}
        self._live_lock = threading.Lock()
        if isinstance(self.compute, ComputeAdapter):
            self.compute.bind_erasure_repository(repo)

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
        )

    def _check_credit_preflight(self, job: dict[str, Any]) -> None:
        if (
            self.billing is not None
            and job.get("user_id")
            and self.billing.get_balance(job["user_id"]) < analysis_cost(1, self.settings)
        ):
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
        if self.billing is None or not job.get("user_id"):
            return
        if block_name == "ingestor":
            self._analysis_price(ctx.job_id)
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
        with self.job_activity(job_id, user_id=user_id) as job:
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
        try:
            with self.job_activity(job_id, claim=item):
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
                        self.repo.complete_queue_item(queue_id, status="cancelled")
                    else:
                        self.repo.complete_queue_item(queue_id, status="completed")
                except asyncio.CancelledError:
                    if self.billing is not None and not action.startswith("rerender_clip:"):
                        self.repo.cancel_job(job_id, completed_charges=self._completed_charges)
                    self.repo.complete_queue_item(queue_id, status="cancelled")
                    raise
                except Exception as exc:
                    self._settle_charges(
                        job_id, {queue_id} if action.startswith("rerender_clip:") else {"analysis", "render"}
                    )
                    if self._is_cancelled(job_id) or isinstance(exc, (JobCancelledError, IngestCancelledError)):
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
                                self.repo.update_job_status(job_id, "failed", unless_cancelled=True)
                self._broadcast(job_id)
        except JobNotFoundError:
            return
        finally:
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

    async def run_block(self, job_id: str, block_name: str, *, user_id: str | None = None) -> dict[str, Any]:
        """Run a single block synchronously under the worker lock."""
        if block_name not in BLOCK_ORDER:
            raise UnknownBlockError(f"Unknown block: {block_name}")

        try:
            with self.job_activity(job_id, user_id=user_id) as job:
                self._check_credit_preflight(job)
                self._enforce_user_active_limit(job)
                if self.is_busy:
                    raise WorkerBusyError("Worker is currently busy running another block")
                async with self._lock:
                    return await self._run_block_internal(job_id, block_name)
        finally:
            self._ensure_dispatcher_awake()

    async def run_all(
        self, job_id: str, *, start_from: str = "ingestor", user_id: str | None = None
    ) -> dict[str, Any]:
        """Run all 6 Lego blocks synchronously under the worker lock (honoring Review Mode)."""
        try:
            with self.job_activity(job_id, user_id=user_id) as job:
                self._check_credit_preflight(job)
                self._enforce_user_active_limit(job)
                if self.is_busy:
                    raise WorkerBusyError("Worker is currently busy running another block")
                async with self._lock:
                    return await self._run_pipeline_internal(job_id, start_from=start_from)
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
        self.repo.update_job_status(job_id, "running", unless_cancelled=True)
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
                self.repo.update_job_status(job_id, "awaiting_selection", unless_cancelled=True)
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
                cancel_check=lambda: self._is_cancelled(job_id),
            ))
            if self._is_cancelled(job_id):
                return job
            self._persist_job_clips_summary(job, target_clip_id=clip_id)
            if key is not None:
                self.repo.settle_billing(job_id, {queue_id}, {key})
            self.storage.cleanup_temp_artifacts(job_id, preserve_raw_clips=True)
            snapshot = self._broadcast(job_id)
            assert snapshot is not None
            return snapshot
        except (Exception, asyncio.CancelledError) as exc:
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
        except (Exception, asyncio.CancelledError) as exc:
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
    ) -> None:
        job_id = job["job_id"]
        workspace = self._build_workspace(job_id)
        ctx = self._build_context(job, workspace)
        current_block = block_names[0]
        started_at: dict[str, float] = {}

        def on_start(b_name: str) -> None:
            nonlocal current_block
            if self._is_cancelled(job_id):
                raise JobCancelledError("Job was cancelled")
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
            await drain_on_cancel(self.compute.execute_media_batch(
                block_names,
                ctx,
                self.registry,
                self.storage,
                on_block_start=on_start,
                on_block_complete=on_complete,
                cancel_check=lambda: self._is_cancelled(job_id),
            ))
        except (Exception, asyncio.CancelledError) as exc:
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
            self.repo.update_job_status(job_id, status_val, unless_cancelled=True)
            self._broadcast(job_id)
            if is_cancelled and not isinstance(exc, asyncio.CancelledError):
                return
            raise

    def select_clips_and_prepare(
        self, job_id: str, selected_clip_ids: list[str], *, enqueue: bool, user_id: str | None = None
    ) -> dict[str, Any]:
        """Confirm and charge a Review Mode selection before starting render work."""
        with self.job_activity(job_id, user_id=user_id) as job:
            self._enforce_user_active_limit(job)
            try:
                plan = ClipsPlanArtifact.model_validate(self.storage.read_json(job_id, "03_clips_plan.json"))
            except FileNotFoundError as exc:
                raise ValueError("Clip selection requires 03_clips_plan.json") from exc
            valid_ids = {clip.clip_id for clip in plan.clips}
            chosen = list(dict.fromkeys(cid for cid in selected_clip_ids if cid in valid_ids))
            if not chosen:
                raise ValueError("selected_clip_ids did not match any curated clip_id")
            try:
                updated = self.repo.select_clips_for_render(
                    job_id, chosen, lambda cfg: render_cost(cfg.output_resolution, self.settings),
                    enqueue=enqueue,
                )
            except JobRecordNotFoundError as exc:
                raise JobNotFoundError(str(exc)) from exc
            snapshot = self._broadcast(job_id) or self.enrich_job(updated)
            if enqueue:
                self._ensure_dispatcher_awake()
            return snapshot

    async def render_selected_clips(self, job_id: str, selected_clip_ids: list[str], *, user_id: str | None = None) -> dict[str, Any]:
        if self.is_busy:
            raise WorkerBusyError("Worker is currently busy running another block")
        try:
            async with self._lock:
                with self.job_activity(job_id, user_id=user_id):
                    self.select_clips_and_prepare(job_id, selected_clip_ids, enqueue=False)
                    try:
                        return await self._run_pipeline_internal(job_id, start_from="clip_fetcher")
                    except (Exception, asyncio.CancelledError):
                        self._settle_charges(job_id, {"render"})
                        self.repo.update_job_status(job_id, "failed", unless_cancelled=True)
                        raise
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
