# Proposal

## Why

Concurrent API requests in `kizoven-api` currently mutate job lifecycle, queue, and clip states without PostgreSQL row locking or single-transaction boundaries:
1. `DELETE /api/jobs/{job_id}` checks status without locking and wipes storage before deleting the database row, racing with `enqueue`, `cancel`, and `rerender`.
2. `PATCH /api/jobs/{job_id}/clips/{clip_id}` reads and rewrites the full row without a lock, dropping concurrent edits and reverting `render_status`/`render_error`.
3. `POST /api/jobs/{job_id}/clips/{clip_id}/rerender` commits `render_status='rendering'` and the `job_queue` insert in separate transactions, stranding clips if enqueue fails.

## What Changes

- Serialize `DELETE /api/jobs/{job_id}` against `enqueue_job`, `cancel_job`, and clip re-render enqueue via PostgreSQL row locking (`FOR UPDATE`), deleting the DB record before cleaning object/local storage.
- Lock the target `job_clips` row during `PATCH /api/jobs/{job_id}/clips/{clip_id}`, merge and validate overrides inside the transaction, and update only `overrides` and `updated_at`.
- Execute `POST /api/jobs/{job_id}/clips/{clip_id}/rerender` validation, `render_status='rendering'` transition, and `rerender_clip:<clip_id>:<start_block>` queue insertion inside a single PostgreSQL transaction using pre-loaded storage artifacts.
- **Out of scope**: `[P1-2]` `JobRunner` concurrent execution override snapshotting and queue dispatch resilience, `[P1-3]` compute/LLM adapters, `[P2-*]` media pipeline edge cases, and `[UI / P0-2]` frontend changes.

## Capabilities

### New Capabilities

- `api-db-atomicity`: Transactional PostgreSQL row-locking and atomicity guarantees for job deletion vs enqueue, clip override patching, and single-clip re-render enqueueing.

### Modified Capabilities

<!-- None -->

## Impact

- Backend code & tests: `kizoven-api/app/storage/db.py`, `kizoven-api/app/orchestrator/runner.py`, `kizoven-api/app/api/routes.py`, `kizoven-api/tests/test_db_queue.py`, and `kizoven-api/tests/test_api.py`.
- No PostgreSQL schema changes, no breaking API request/response payload changes, and aligned with `docs/static/DECISIONS.md` (`D-004`, `D-005`, `D-008`).
