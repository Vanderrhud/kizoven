# Tasks

## 1. Repository Atomic Primitives (`kizoven-api/app/storage/db.py`)

- [x] 1.1 Define `JobRecordNotFoundError`, `ClipRecordNotFoundError`, `JobActiveError`, and `JobStateConflictError` in `kizoven-api/app/storage/db.py` and verify callers can import and distinguish them without importing FastAPI.
- [x] 1.2 Extract `_enqueue_in_tx` and update `enqueue_job` and `cancel_job` to lock `SELECT * FROM jobs WHERE job_id = %s FOR UPDATE`, verifying missing jobs raise `JobRecordNotFoundError` on enqueue instead of `ForeignKeyViolation`.
- [x] 1.3 Add `delete_job_if_inactive(job_id, *, in_memory_active=False)` with `FOR UPDATE` locking on `jobs` plus active checks (`in_memory_active`, `jobs.status`, active `job_queue` rows, and `job_clips.render_status = 'rendering'`), keeping `delete_job` compatible for direct cleanup callers, and verify concurrent lock contention/409/deletion behavior via tests in `kizoven-api/tests/test_db_queue.py`.
- [x] 1.4 Add `patch_job_clip_overrides(job_id, clip_id, merge_and_validate)` locking only `job_clips FOR UPDATE` and updating only `overrides` and `updated_at`, and verify concurrent disjoint edits and preserved `render_status`/`render_error` plus rollback on invalid validation in `kizoven-api/tests/test_db_queue.py`.
- [x] 1.5 Add `enqueue_clip_rerender_atomic(job_id, clip_id, prepare_rerender)` locking `jobs` then `job_clips` in one transaction (`status == 'completed'`, `job_clips` update, `_enqueue_in_tx`), and verify single-transaction commit and full rollback on preparation/queue error in `kizoven-api/tests/test_db_queue.py`.

## 2. Runner Helpers & Route Integration (`kizoven-api/app/orchestrator/runner.py`, `kizoven-api/app/api/routes.py`)

- [x] 2.1 Add `load_clip_rerender_artifacts`, pure `compute_clip_required_blocks_from_artifacts`, and `request_clip_rerender` in `kizoven-api/app/orchestrator/runner.py`, keeping `compute_clip_required_blocks` backwards-compatible and translating `JobRecordNotFoundError` to `JobNotFoundError` in `enqueue` and `enqueue_clip_rerender`; verify existing runner tests continue to pass.
- [x] 2.2 Update `DELETE /api/jobs/{job_id}` in `kizoven-api/app/api/routes.py` to validate `job_id` first (`400`), execute `delete_job_if_inactive` (`404`/`409`) checking `runner._lock.locked() or (job_id in runner._live_job_counts)`, and call `storage.delete_job_storage` only after DB commit; verify with API concurrency and invalid-ID tests in `kizoven-api/tests/test_api.py`.
- [x] 2.3 Update `PATCH /api/jobs/{job_id}/clips/{clip_id}` and `POST /api/jobs/{job_id}/clips/{clip_id}/rerender` in `kizoven-api/app/api/routes.py` to pre-load storage artifacts outside DB locks and execute locked DB updates (`patch_job_clip_overrides` for persisted clips; `request_clip_rerender` before `drain_queue_once` for rerender); verify concurrent `PATCH`, `PATCH` vs `render_status`, `rerender` rollback/409/404, and plan-only clip behavior in `kizoven-api/tests/test_api.py`.

## 3. Integration Verification

- [x] 3.1 Run `openspec validate harden-api-db-atomicity --strict` from `/root/kizoven` and confirm 0 errors and 0 warnings.
- [x] 3.2 Run `.venv/bin/python -m pytest -q` in `/root/kizoven/kizoven-api` against PostgreSQL and confirm the full backend test suite passes with zero failures.
