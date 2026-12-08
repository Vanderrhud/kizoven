# Design

## Context

`kizoven-api` uses PostgreSQL (`psycopg` with connection pool in `app/storage/db.py`) for jobs, blocks, queue items, and `job_clips`, orchestrated by `JobRunner` (`app/orchestrator/runner.py`) behind FastAPI routes (`app/api/routes.py`).

Currently, multi-step state mutations in three endpoints span separate transactions or rely on unlocked read-modify-write sequences (see `proposal.md` for motivation):
- `DELETE /api/jobs/{job_id}` reads `get_job`, runs `storage.delete_job_storage(job_id)` first, and then executes an unguarded `DELETE FROM jobs` without locking `jobs`.
- `PATCH /api/jobs/{job_id}/clips/{clip_id}` loads `clip_row` outside a lock, merges `ClipOverrides` in Python, and calls `update_job_clip_render_state` re-sending stale `render_status` and `render_error`.
- `POST /api/jobs/{job_id}/clips/{clip_id}/rerender` commits `render_status = 'rendering'` in `update_job_clip_render_state` and only later opens a second transaction in `enqueue_clip_rerender` -> `enqueue_job`.

Constraint from `docs/static/DECISIONS.md`: no PostgreSQL schema/migration changes (`D-005`), no FastAPI/Pydantic dependency leaks into `db.py`, and zero network/storage I/O held inside PostgreSQL row locks.

## Goals / Non-Goals

**Goals:**
- Enforce strict, deadlock-free PostgreSQL row locking (`FOR UPDATE`) across job deletion, enqueue, cancellation, clip override patching, and single-clip re-render enqueueing.
- Keep all storage/object-store operations (`StorageAdapter.exists`, `read_json`, `delete_job_storage`) strictly outside database transactions.
- Preserve existing HTTP response shapes, SSE notification timing, and backwards compatibility for repository/runner callers and tests.

**Non-Goals:**
- Runtime override-snapshot races inside `JobRunner._run_single_clip_rerender`, `drain_queue_once` slot over-claiming, dispatcher wake-up after sync runs, or silent manifest errors (deferred to `[P1-2]`).
- Compute or LLM adapter cancellation/resilience (`[P1-3]`), media pipeline edge cases (`[P2-*]`), or frontend changes (`[UI / P0-2]`).

## Decisions

### 1. Typed Domain Exceptions in `app/storage/db.py`

Define four lightweight exceptions in `app/storage/db.py` so PostgreSQL transaction methods can report exact failure causes without importing FastAPI (`HTTPException`) or creating circular imports with `runner.py`:
- `JobRecordNotFoundError(KeyError)` — parent `jobs` row does not exist (including when deleted concurrently).
- `ClipRecordNotFoundError(KeyError)` — target `job_clips` row does not exist.
- `JobActiveError(RuntimeError)` — deletion blocked because active execution, queued/claimed queue work, or rendering clips exist.
- `JobStateConflictError(RuntimeError)` — state precondition violated (e.g., `rerender` requested when `jobs.status != 'completed'`).

*Alternative considered*: Returning tuple status codes or string enums from `db.py`. Rejected because exceptions naturally trigger `with conn:` transaction rollback and map cleanly to `404`/`409`/`400` in `runner.py` and `routes.py`.

### 2. Deadlock-Free PostgreSQL Lock Ordering & Atomic Repository Methods

Enforce a single canonical lock hierarchy across all transactional methods: **`jobs` → `job_clips` → `job_queue`**. Because `ON DELETE CASCADE` on `job_clips` and `job_queue` acquires locks downward from `jobs`, no transaction may lock `job_clips` or `job_queue` and then acquire a lock on `jobs`.

- **Shared internal queue helper `_enqueue_in_tx(conn, job_id, action, *, preserve_job_status, now)`**: Deduplicates or inserts into `job_queue` and updates `jobs.status = 'queued'` (unless `preserve_job_status` or `rerender_clip:*`) within an caller-owned connection that already holds `jobs FOR UPDATE`.
- **`enqueue_job(job_id, action="run_all", *, preserve_job_status=False)`**: Acquires `SELECT * FROM jobs WHERE job_id = %s FOR UPDATE`. Raises `JobRecordNotFoundError` if missing, then calls `_enqueue_in_tx`. This eliminates both the `DELETE` race and `ForeignKeyViolation` (`500`).
- **`cancel_job(job_id)`**: Acquires `SELECT * FROM jobs WHERE job_id = %s FOR UPDATE` before cancelling `job_queue`, `job_blocks`, and `jobs`, serializing cancellation against concurrent `enqueue` and `delete`.
- **`delete_job_if_inactive(job_id, *, in_memory_active=False) -> bool`**: Acquires `SELECT * FROM jobs WHERE job_id = %s FOR UPDATE`. Returns `False` if the job does not exist (`404`). Otherwise checks:
  1. `in_memory_active` (`runner._lock.locked()` or `job_id in runner._live_job_counts`),
  2. `row["status"] in ("queued", "running")`,
  3. existence of any `job_queue` row for `job_id` with `status IN ('queued', 'claimed')`, and
  4. existence of any `job_clips` row for `job_id` with `render_status = 'rendering'`.
  If any active condition holds, raises `JobActiveError("Cannot delete an active (queued or running) job; cancel it first.")`. Otherwise executes `DELETE FROM jobs WHERE job_id = %s` and returns `True`. Keep existing `delete_job(job_id)` intact for internal test cleanup callers.
- **`patch_job_clip_overrides(job_id, clip_id, merge_and_validate) -> dict[str, Any]`**: Locks ONLY the target clip row (`SELECT * FROM job_clips WHERE job_id = %s AND clip_id = %s FOR UPDATE`), raising `ClipRecordNotFoundError` if missing. Invokes `merge_and_validate(normalized_clip_row)` to compute the validated `ClipOverrides` dict in memory, then executes an explicit column-narrowed `UPDATE job_clips SET overrides = %s::jsonb, updated_at = %s WHERE job_id = %s AND clip_id = %s` (never touching `render_status` or `render_error`). Locking only `job_clips` and updating non-key columns creates zero deadlock cycle with `DELETE FROM jobs`.
- **`enqueue_clip_rerender_atomic(job_id, clip_id, prepare_rerender) -> dict[str, Any]`**: Acquires `SELECT * FROM jobs WHERE job_id = %s FOR UPDATE` (raises `JobRecordNotFoundError` if missing; raises `JobStateConflictError` if `status != 'completed'`), then acquires `SELECT * FROM job_clips WHERE job_id = %s AND clip_id = %s FOR UPDATE` (raises `ClipRecordNotFoundError` if missing). Invokes `prepare_rerender(dict(job_row), self._normalize_clip_row(clip_row))` returning `(merged_overrides_dict, start_block)`, updates `job_clips` (`render_status = 'rendering'`, `render_error = NULL`, `overrides`, `updated_at`), and calls `_enqueue_in_tx(conn, job_id, f"rerender_clip:{clip_id}:{start_block}", preserve_job_status=True, now=now)`. Any exception rolls back both writes.

*Alternative considered*: Using `SERIALIZABLE` isolation instead of `FOR UPDATE`. Rejected because `SERIALIZABLE` requires application-wide retry loops on `SerializationFailure` across unrelated queries, whereas `FOR UPDATE` with fixed lock order is deterministic under `READ COMMITTED`.

### 3. DB-First Deletion Sequence in `DELETE /api/jobs/{job_id}`

Change `delete_job(job_id, request)` order to:
1. Validate `job_id` first via `validate_job_id(job_id)` (`400 Bad Request` on invalid ID before touching DB or storage).
2. Commit DB deletion under row lock via `runner.repo.delete_job_if_inactive(job_id, in_memory_active=runner._lock.locked() or (job_id in runner._live_job_counts))` (`404` if `False`, `409` on `JobActiveError`).
3. Call `runner.storage.delete_job_storage(job_id)`.

*Alternative considered*: Holding the `jobs FOR UPDATE` lock across `storage.delete_job_storage(job_id)`. Rejected because R2 deletion executes multiple network `list_objects` / `delete_object` calls and holding PostgreSQL locks across remote I/O risks connection-pool starvation and timeout aborts.

### 4. Pre-Loaded Artifacts for Lock-Free `PATCH` & `rerender` Validation

Refactor `JobRunner` in `app/orchestrator/runner.py`:
- Add `load_clip_rerender_artifacts(job_id, clip_id) -> dict[str, Any]` to read `clips_raw/<clip_id>.mp4` existence plus optional `01_meta.json`, `03_clips_plan.json`, `04_clips_raw.json`, and `04_crop_plan.json` from `self.storage` before any DB row lock.
- Extract pure in-memory `compute_clip_required_blocks_from_artifacts(job_config, clip_id, new_overrides, *, prev_overrides=None, artifacts)` and keep `compute_clip_required_blocks(...)` delegating to it so existing callers remain unchanged.
- Add `request_clip_rerender(job_id, clip_id, prepare_rerender) -> dict[str, Any]` which calls `self.repo.enqueue_clip_rerender_atomic(...)`, maps `JobRecordNotFoundError` → `JobNotFoundError`, then triggers `self._broadcast(job_id)` and `self._ensure_dispatcher_awake()`.
- Update `enqueue` and `enqueue_clip_rerender` to catch `JobRecordNotFoundError` → `JobNotFoundError` and handle `_broadcast` returning `None` gracefully instead of asserting.

In `app/api/routes.py`:
- **`patch_clip_overrides`**: Pre-load editor context and rerender artifacts. When `clip_row is None` (plan-only clip before persistence), validate in memory against `plan_clip` and return `required_blocks`. When `clip_row is not None`, execute `runner.repo.patch_job_clip_overrides(job_id, clip_id, merge_and_validate)` inside a lock, converting `ValueError` → `HTTP 400` and `ClipRecordNotFoundError` → `HTTP 404` (and compute `required_blocks` using the locked baseline + merged overrides).
- **`rerender_clip`**: Pre-load `plan_clip`, `source_duration_sec`, and `artifacts` before calling `runner.request_clip_rerender(...)`, translating `ClipOverrides`/trim `ValueError` → `HTTP 400`, `JobStateConflictError` → `HTTP 409`, and `JobNotFoundError`/`ClipRecordNotFoundError` → `HTTP 404`, then `await runner.drain_queue_once()` cleanly outside the DB transaction.

## Risks / Trade-offs

- **R2 cleanup failure after committed `DELETE`** → Deleting DB before storage guarantees no queued or active worker ever operates on half-deleted storage; if S3/R2 deletion fails transiently after DB commit, stale objects remain invisible to APIs and are reclaimed by storage retention/cleanup jobs.
- **Holding `runner._lock.locked()` check in `delete_job_if_inactive`** → Sync endpoints (`run_all`, `run_block` without `async_mode`) do not insert into `job_queue` or always hold `jobs.status = 'running'` at initial lock acquisition; checking `runner._lock.locked() or (job_id in runner._live_job_counts)` preserves the existing sync worker guard while also catching per-job background tasks.
- **No `job_clips` row during concurrent `DELETE` + `PATCH`** → `_load_clip_editor_context` raises `404` when `job` disappears first; if `job` is deleted right after `_load_clip_editor_context` succeeds for a persisted clip, `patch_job_clip_overrides` sees `clip_row is None` via cascade and raises `ClipRecordNotFoundError` (`404`). For a plan-only clip where `clip_row is None` initially, `routes.py` can re-check `runner.repo.get_job(job_id)` or rely on plan artifacts without crashing on DB writes.
