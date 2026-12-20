# Tasks

## 1. Configuration & PostgreSQL Durable Events / Notify Layer

- [x] 1.1 Add `embedded_worker: bool = True`, `worker_poll_interval_sec: float = 1.0`, and `sse_poll_interval_sec: float = 0.5` settings to `kizoven-api/app/config.py` and verify default and env-override parsing via unit tests in `kizoven-api/tests/test_db_queue.py`.
- [x] 1.2 Add the `job_events` table (`event_id BIGSERIAL PRIMARY KEY`, `job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE`, `event_type`, `payload JSONB`, `created_at`, index on `(job_id, event_id)`) plus `append_job_event`, `list_job_events`, `get_latest_job_event_id`, and transactional `pg_notify('kizoven_job_events', ...)` / `pg_notify('kizoven_job_queue', ...)` (on `enqueue_job`) in `kizoven-api/app/storage/db.py`, and verify persistence, monotonic ordering, cascade deletion, and notification delivery with targeted `pytest tests/test_db_queue.py`.

## 2. Shared PostgreSQL Listener Hub & Durable Cross-Process SSE

- [x] 2.1 Implement a lightweight PostgreSQL `LISTEN` notification hub (using a dedicated autocommit connection outside the query pool with automatic reconnect and polling fallback) and integrate durable event publishing into `JobRunner._broadcast` in `kizoven-api/app/orchestrator/runner.py`, verifying that broadcasts persist rows to `job_events` and notify cross-process waiters in `kizoven-api/tests/test_worker_sse.py`.
- [x] 2.2 Upgrade `GET /api/jobs/{job_id}/events` in `kizoven-api/app/api/routes.py` to emit SSE `id:` headers, support `Last-Event-ID` header and `after_event_id` query cursor replay, tail cross-process `job_events` via the listener hub with polling fallback, and enforce session/ownership authorization on every frame and heartbeat, verifying replay, fresh-connect cursoring, cross-process delivery, and session revocation in `kizoven-api/tests/test_worker_sse.py` and `kizoven-api/tests/test_api.py`.

## 3. Control-Plane Isolation & Standalone Worker Process

- [x] 3.1 Gate background queue draining and worker lifecycle loops behind `embedded_worker` in `kizoven-api/app/orchestrator/runner.py` and `kizoven-api/app/main.py` (while providing an explicit `worker_drain_once()` / `force=True` path for the standalone worker), and verify in `kizoven-api/tests/test_worker_sse.py` that an API app running with `EMBEDDED_WORKER=false` enqueues items without claiming them or running worker startup/reconciliation loops.
- [x] 3.2 Create the standalone worker module `kizoven-api/app/worker.py` runnable via `python -m app.worker` (with `--once` mode, `kizoven_job_queue` `LISTEN` wake-up + `worker_poll_interval_sec` fallback, lease-aware startup recovery, periodic stale reconciliation, durable media cleanup sweeps, and clean `SIGTERM`/`SIGINT` shutdown), and verify end-to-end API (`EMBEDDED_WORKER=false`) + standalone worker execution and cross-process SSE delivery in `kizoven-api/tests/test_worker_sse.py`.

## 4. Documentation & Full Verification

- [x] 4.1 Update `docs/living/ARCHITECTURE.md` and `README.md` to document `EMBEDDED_WORKER=false`, `python -m app.worker`, and PostgreSQL `job_events` + `LISTEN/NOTIFY` cross-process SSE delivery without recording metrics or test counts, and verify `openspec validate --all --strict` passes.
- [x] 4.2 Run the affected tests (`tests/test_worker_sse.py`, `tests/test_db_queue.py`, `tests/test_api.py`) and then the full `kizoven-api` pytest suite (`env -u PROBE_TIMEOUT_SEC DATABASE_URL="postgresql://autoclipper:autoclipper@127.0.0.1:5432/autoclipper_test" STORAGE_BACKEND=local COMPUTE_BACKEND=local .venv/bin/python -m pytest -q --tb=short`) and confirm zero failures.

## Workflow follow-up

- Review `git diff` and verify against OpenSpec requirements before archiving `separate-worker-and-durable-sse`.
- Archive the change, commit locally, and update `Kokpit Kizoven`.
