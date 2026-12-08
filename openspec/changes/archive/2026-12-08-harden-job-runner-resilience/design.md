# Design

## Context

`JobRunner` (`kizoven-api/app/orchestrator/runner.py`) coordinates block execution, background queue draining, SSE broadcasting, and single-clip re-renders on top of `JobRepository` (`kizoven-api/app/storage/db.py`). See [proposal.md](proposal.md) for the five observed failure modes, [ARCHITECTURE.md](../../docs/living/ARCHITECTURE.md) for component boundaries, and [api-db-atomicity/spec.md](../../specs/api-db-atomicity/spec.md) for PostgreSQL lock-ordering rules (`jobs` -> `job_blocks` / `job_clips` -> `job_queue`).

Currently:
- `_persist_job_clips_summary` reads `job_clips` before acquiring a transaction lock and passes `"overrides": existing.get("overrides") or {}` plus fixed `"render_status": "ready"` to `upsert_job_clip`.
- `_enqueue_in_tx` deduplicates `rerender_clip` items against `status IN ('queued', 'claimed')`, while `claim_next_queue_item` does not serialize claimed work per `job_id`.
- `drain_queue_once` checks `compute.active_sandboxes < compute.max_sandboxes` synchronously across `asyncio.create_task(...)` without pre-reserving slots before yielding to the event loop.
- Synchronous `run_all` and `run_block` exit their `async with self._lock:` block without calling `_ensure_dispatcher_awake()`.
- `_process_queue_item` only updates `job_queue` on exceptions, so pre-execution failures such as `MissingPrerequisiteError` in queued `run_block` leave `jobs.status = 'queued'`.
- `recover_orphaned_jobs` and `reconcile_stale_jobs` never clean up orphaned `job_clips` rows in `render_status = 'rendering'`, and `reconcile_stale_jobs` only appends to `reconciled` when `UPDATE jobs ... WHERE status = 'running'` affects a row.

## Goals / Non-Goals

**Goals:**
- Preserve concurrent `PATCH` overrides atomically during single-clip re-render persistence and avoid dropping/overlapping follow-up re-renders for the same `(job_id, clip_id)`.
- Reserve dispatcher slots synchronously before `claim_next_queue_item` so `drain_queue_once` never over-claims queued backlogs, and release reservations without leaks across all exit/cancellation paths.
- Wake the queue dispatcher after synchronous `run_all`/`run_block` release `_lock`, on both success and failure.
- Ensure queued non-rerender pre-execution errors (especially `run_block` prerequisite failures) transition target blocks and still-active parent jobs cleanly to `failed` while keeping synchronous `run_block` HTTP 400 non-mutating.
- Fail noisily when a single-clip re-render produces a missing/invalid `06_render_manifest.json` or misses `target_clip_id`, and clean up orphaned `rendering` clip rows during single-worker crash/stale recovery.

**Non-Goals:**
- Multi-worker distributed lease heartbeats / cross-process `worker_id` ownership checks in `startup_recover` are explicitly deferred until multi-worker deployment topology is decided (see [ARCHITECTURE.md](../../docs/living/ARCHITECTURE.md)). Current single-worker `startup_recover` remains immediate on boot while gaining orphaned `rendering`-clip recovery.

## Decisions

### 1. Atomic Override Preservation and Pending Re-Render Guard (`db.py`)
- Extend `JobRepository.upsert_job_clip(job_id, user_id, clip, *, preserve_rendering_if_queued: bool = False)` and `JobRepository.update_job_clip_render_state(..., preserve_rendering_if_queued: bool = False)`.
- **Override preservation**: In `upsert_job_clip`, check whether `"overrides"` is omitted or `None` in `clip`. When omitted/`None`, insert `'{}'::jsonb` for new rows and pass `NULL` (or omit/preserve via `COALESCE(EXCLUDED.overrides, job_clips.overrides)`) so PostgreSQL retains the latest committed `job_clips.overrides` atomically under the `jobs FOR UPDATE` lock without overwriting concurrent `PATCH` edits.
  - *Alternative considered*: Re-reading `job_clips` inside `_persist_job_clips_summary` before calling `upsert_job_clip`. Rejected because any read before the upsert transaction still races with a concurrent `PATCH`.
- **Pending re-render check**: When `preserve_rendering_if_queued=True`, under the `jobs FOR UPDATE` lock execute:
  ```sql
  SELECT 1 FROM job_queue
  WHERE job_id = %s AND status = 'queued' AND starts_with(action, %s)
  LIMIT 1
  ```
  with prefix `f"rerender_clip:{clip_id}:"` (using `starts_with` rather than `LIKE` avoids wildcard interpretation of `_` in clip IDs such as `clip_01`). If a pending `queued` re-render exists, write `render_status = 'rendering'` and `render_error = NULL` instead of `ready` or `failed`.
- Update `_persist_job_clips_summary(job, *, target_clip_id=None)` so single-clip re-renders omit `"overrides"` from the row dict and pass `preserve_rendering_if_queued=True`, and update `_run_single_clip_rerender`'s exception handler to pass `preserve_rendering_if_queued=True`.

### 2. Re-Render Deduplication Narrowing and Per-Job Claim Serialization (`db.py`)
- **Deduplication**: In `_enqueue_in_tx`, when `action.startswith("rerender_clip:")`, deduplicate only against rows with `status = 'queued'` (removing `'claimed'`). Duplicate clicks while still `queued` continue to deduplicate, whereas a follow-up re-render submitted while an earlier one is already running (`claimed`) enqueues cleanly. Non-rerender whole-job actions keep `status IN ('queued', 'claimed')` deduplication.
- **Per-job serialization**: Update `claim_next_queue_item` to atomically claim the oldest `queued` item whose parent job has no other `claimed` item, acquiring `FOR UPDATE OF j, q SKIP LOCKED`:
  ```sql
  WITH candidate AS (
      SELECT q.queue_id
      FROM job_queue q
      JOIN jobs j ON j.job_id = q.job_id
      WHERE q.status = 'queued'
        AND NOT EXISTS (
            SELECT 1 FROM job_queue q2
            WHERE q2.job_id = q.job_id AND q2.status = 'claimed'
        )
      ORDER BY q.created_at ASC
      FOR UPDATE OF j, q SKIP LOCKED
      LIMIT 1
  )
  UPDATE job_queue
  SET status = 'claimed', worker_id = %s, heartbeat_at = %s, updated_at = %s
  FROM candidate
  WHERE job_queue.queue_id = candidate.queue_id
  RETURNING job_queue.*
  ```
  Wait-free `SKIP LOCKED` respects the `jobs -> job_queue` lock hierarchy and avoids blocking behind active transactions on unrelated jobs while preventing two slots from concurrently executing items for the same `job_id`.
  - *Alternative considered*: Serializing in memory with per-job `asyncio.Lock` inside `JobRunner`. Rejected because claiming into `claimed` before holding a slot would waste concurrency slots on blocked follow-ups and would not protect across processes.

### 3. Synchronous Slot Reservation Accounting in `JobRunner` (`runner.py`)
- Track `self._reserved_slots: int = 0` (claimed or being-claimed queue tasks owned by this runner) and `self._pending_compute_slots: int = 0` (subset of `_reserved_slots` that has not yet called `self.compute.execute_*`).
- Define property `_occupied_slots -> int`:
  ```python
  sync_slot = 1 if self._lock.locked() else 0
  return max(
      self.compute.active_sandboxes + self._pending_compute_slots,
      self._reserved_slots + sync_slot,
  )
  ```
  - Why this formula works: When a runner task has claimed an item and has not yet entered compute, `_reserved_slots = 1` and `_pending_compute_slots = 1`; once it calls `on_compute_enter()`, `_pending_compute_slots` drops to `0` just before `compute.active_sandboxes` increments (preventing double counting). Meanwhile, external `compute.active_sandboxes` (such as E2B URL probes) and synchronous `_lock` runs are included without undercounting.
- Update `is_busy` to `self._lock.locked() or (self._occupied_slots >= self.compute.max_sandboxes)`.
- In `drain_queue_once`:
  - Loop `while self._occupied_slots < self.compute.max_sandboxes:`.
  - Synchronously increment `self._reserved_slots += 1` and `self._pending_compute_slots += 1` **before** calling `self.repo.claim_next_queue_item()`.
  - If `claim_next_queue_item()` returns `None` or raises, immediately decrement both counters before returning or re-raising.
  - Attach idempotent `on_compute_enter` and `on_slot_release` callbacks to `_process_queue_item`:
    - `on_compute_enter` clears this slot's pending flag once right before calling `self.compute.execute_*` in `_run_single_clip_rerender`, `_execute_single_block`, and `_execute_media_batch_blocks`.
    - `on_slot_release` decrements any still-pending `_pending_compute_slots` and decrements `_reserved_slots` at most once. It runs inside `_process_queue_item`'s `finally` block **before** calling `self._ensure_dispatcher_awake()`, and is also registered on `task.add_done_callback(...)` so cancellation before the coroutine starts never leaks slots.

### 4. Synchronous Dispatcher Wake-Up (`runner.py`)
- Keep all upfront validation (`UnknownBlockError`, `JobNotFoundError`, `UserActiveJobLimitError`, `WorkerBusyError`) before `async with self._lock:` in `run_block` and `run_all` so rejected requests raise immediately without side effects.
- Wrap `async with self._lock:` in `try: ... finally: self._ensure_dispatcher_awake()` (outside `async with self._lock:` so `_lock.locked()` is already `False` and `_unmark_job_live` has already run). `_ensure_dispatcher_awake()` spawns `drain_queue_once()` only when `self._dispatcher_task` is `None` or `.done()` and an event loop is running.

### 5. Pre-Execution Failure Handling for Queued `run_block` (`runner.py`)
- Leave synchronous `run_block` -> `_run_block_internal` -> `_execute_single_block` unchanged so synchronous `POST /api/jobs/{job_id}/run/{block_name}` continues returning HTTP 400 on `MissingPrerequisiteError` without failing a `created` job.
- In `_process_queue_item`'s `except Exception as exc:` branch (when not cancelled and `not action.startswith("rerender_clip:")`):
  - If `action.startswith("run_block:")`, extract `block_name` and, when `block_name in BLOCK_ORDER`, inspect the job/block and mark `block_name` as `status="failed"` with `error_message=str(exc)` (if not already `failed` or `cancelled`).
  - If the parent job exists and `job["status"] in ("queued", "running")`, transition `jobs.status` to `"failed"` via `self.repo.update_job_status(job_id, "failed")`.
  - `_process_queue_item`'s existing `finally` block broadcasts the updated job snapshot to SSE subscribers.

### 6. Explicit Single-Clip Manifest Validation and Orphan Rendering-Clip Recovery (`runner.py`, `db.py`)
- **Strict single-clip manifest persistence**: In `_persist_job_clips_summary(job, *, target_clip_id=None)`:
  - When `target_clip_id is not None`: raise `RuntimeError` if `06_render_manifest.json` does not exist, fails `RenderManifestArtifact.model_validate(...)`, or contains no `out.clip_id == target_clip_id` entry (`not rows`). `_run_single_clip_rerender` catches the error, marks the clip `render_status = "failed"` (via `preserve_rendering_if_queued=True`) with descriptive `render_error`, broadcasts, and re-raises so `_process_queue_item` marks `job_queue` `failed`.
  - When `target_clip_id is None` (full pipeline run): keep existing lenient early return on missing/empty manifest (preserving tests that omit manifests in stub setups).
- **Orphan & stale recovery for `rendering` clips (`db.py`)**:
  - In `recover_orphaned_jobs`: extend the `job_id` candidate selection to include `OR job_id IN (SELECT job_id FROM job_clips WHERE render_status = 'rendering')`. Under `ORDER BY job_id FOR UPDATE`, update `job_blocks`, then `job_clips` (setting `render_status = 'failed'`, `render_error = COALESCE(render_error, %s)`, `updated_at = %s` only where `render_status = 'rendering'` and `NOT EXISTS (SELECT 1 FROM job_queue q WHERE q.job_id = job_clips.job_id AND q.status = 'queued' AND starts_with(q.action, 'rerender_clip:' || job_clips.clip_id || ':'))`), then `job_queue` (`status = 'failed'` where `'claimed'`), then `jobs` (`status = 'failed'` where `'running'`). Order `job_clips` before `job_queue` to strictly preserve lock order `jobs -> job_clips -> job_queue`. Return count of affected jobs (`jobs.status = 'running'` recovered OR jobs with recovered `rendering` clips / `claimed` items).
  - In `reconcile_stale_jobs`: include candidate `job_id`s from `job_clips WHERE render_status = 'rendering' AND updated_at < %s` in addition to stale `jobs` and `job_queue` rows. Under `SELECT job_id FROM jobs ... FOR UPDATE`, fail `job_blocks`, non-queued `job_clips` (`render_status = 'rendering'`), `job_queue` (`status = 'claimed'`), and `jobs` (`status = 'running'`), and append `jid` to `reconciled` whenever any of those updates (`job_count + block_count + clip_count + queue_count > 0`) modified rows so `JobRunner.reconcile_stale_jobs()` broadcasts SSE snapshots for completed jobs with recovered clip renders.

## Risks / Trade-offs

- **Queue wait latency on `drain_queue_once` after `on_compute_enter`** -> Inside `LocalComputeAdapter` and `E2BSandboxComputeAdapter`, `execute_*` blocks on `async with self._sem:` before incrementing `self._active`. If external traffic holds `self._sem` when `on_compute_enter` clears `_pending_compute_slots`, `_occupied_slots` remains bounded by `max(active + pending, reserved + sync)` because `_reserved_slots` stays `1` until task completion! That guarantees no over-claiming even if `_sem` is contended momentarily.
- **Locking `jobs` in `claim_next_queue_item`** -> Because `claim_next_queue_item` uses `FOR UPDATE OF j, q SKIP LOCKED`, an active delete/enqueue/rerender transaction holding a lock on `jobs` simply causes the claim query to skip that `job_id` cleanly instead of blocking or deadlocking.
- **Test compatibility for `claim_next_queue_item`** -> Existing queue tests in `test_db_queue.py` and `test_api.py` insert valid `jobs` rows before queueing items, so joining `jobs` in `claim_next_queue_item` satisfies all existing callers.
