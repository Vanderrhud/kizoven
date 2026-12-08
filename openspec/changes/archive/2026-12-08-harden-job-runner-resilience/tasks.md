# Tasks

## 1. Repository Queue, Upsert, and Recovery Hardening (`db.py`)

- [x] 1.1 Update `JobRepository.upsert_job_clip` and `JobRepository.update_job_clip_render_state` in `kizoven-api/app/storage/db.py` to support omitting `"overrides"` (preserving committed `job_clips.overrides` atomically via `COALESCE(EXCLUDED.overrides, job_clips.overrides)`) and adding `preserve_rendering_if_queued: bool = False` (checking `job_queue` with `starts_with(action, ...)` under `jobs FOR UPDATE`); verify with PostgreSQL tests in `kizoven-api/tests/test_db_queue.py`.
- [x] 1.2 Narrow `rerender_clip:` deduplication in `JobRepository._enqueue_in_tx` from `status IN ('queued', 'claimed')` to `status = 'queued'`, and update `JobRepository.claim_next_queue_item` to join `jobs` with `NOT EXISTS (... status = 'claimed')` and `FOR UPDATE OF j, q SKIP LOCKED`; verify per-job serialization and follow-up enqueue behavior in `kizoven-api/tests/test_db_queue.py`.
- [x] 1.3 Extend `JobRepository.recover_orphaned_jobs` and `JobRepository.reconcile_stale_jobs` in `kizoven-api/app/storage/db.py` (preserving `jobs -> job_clips -> job_queue` lock order) to fail orphaned/stale `job_clips` stuck in `render_status = 'rendering'` without a pending `queued` rerender while keeping clips with pending `queued` rerenders in `rendering`, and return/broadcast completed jobs whose stale clips or claimed queue items were reconciled; verify with PostgreSQL recovery tests in `kizoven-api/tests/test_db_queue.py`.

## 2. JobRunner Dispatch, Rerender, and Failure Handling (`runner.py`)

- [x] 2.1 Add synchronous slot reservation accounting (`_reserved_slots`, `_pending_compute_slots`, `_occupied_slots`, updated `is_busy`) in `JobRunner` (`kizoven-api/app/orchestrator/runner.py`) with `on_compute_enter` and idempotent `on_slot_release` callbacks across `drain_queue_once`, `_process_queue_item`, `_run_single_clip_rerender`, `_execute_single_block`, and `_execute_media_batch_blocks`; verify with concurrent drain/slot-limit tests in `kizoven-api/tests/test_api.py`.
- [x] 2.2 Wake the background queue dispatcher in `finally: self._ensure_dispatcher_awake()` outside `async with self._lock:` in `JobRunner.run_all` and `JobRunner.run_block`, while keeping pre-lock validation errors (`WorkerBusyError`, `UnknownBlockError`, `JobNotFoundError`, `UserActiveJobLimitError`) side-effect-free; verify queued work auto-dispatches after sync success and failure in `kizoven-api/tests/test_api.py`.
- [x] 2.3 Update `JobRunner._process_queue_item` to fail targeted valid blocks and still-`queued`/`running` parent jobs on queued non-rerender pre-execution errors (including `run_block` `MissingPrerequisiteError`) while keeping synchronous `POST /api/jobs/{job_id}/run/{block_name}` HTTP 400 non-mutating; verify in `kizoven-api/tests/test_api.py`.
- [x] 2.4 Update `JobRunner._persist_job_clips_summary` and `JobRunner._run_single_clip_rerender` so single-clip rerenders omit `"overrides"`, pass `preserve_rendering_if_queued=True`, and raise a descriptive error on missing/invalid `06_render_manifest.json` or missing `target_clip_id` (transitioning `job_clips.render_status` to `failed` or keeping `rendering` if another rerender is queued); verify in `kizoven-api/tests/test_api.py`.

## 3. Automated Tests and Verification (`test_db_queue.py`, `test_api.py`)

- [x] 3.1 Run the targeted PostgreSQL queue and API test suites against live `autoclipper_test` (`cd kizoven-api && .venv/bin/python -m pytest -q tests/test_db_queue.py tests/test_api.py`) and confirm all new and existing concurrency/rerender/recovery cases pass.
- [x] 3.2 Run the full `kizoven-api` test suite (`cd kizoven-api && .venv/bin/python -m pytest -q`) and `openspec validate "harden-job-runner-resilience" --strict` to confirm zero regressions.
