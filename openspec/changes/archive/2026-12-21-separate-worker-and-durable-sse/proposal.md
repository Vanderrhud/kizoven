# Proposal

## Why

The HTTP API process (`kizoven-api`) currently runs heavy video processing inside the same process as user-facing requests and delivers Server-Sent Events (SSE) strictly through in-memory queues (`JobRunner._subscribers`). Separating execution into a dedicated worker process and persisting job progress events in PostgreSQL prepares Kizoven for Wave A's two-engine architecture so API restarts do not drop live progress updates or compete with media workloads, without introducing a new infrastructure dependency such as Redis.

## What Changes

- Add a standalone worker process entrypoint (`python -m app.worker`) that runs PostgreSQL-leased queue claiming, expiry-only startup and periodic stale recovery, durable media cleanup sweeps, and graceful `SIGTERM`/`SIGINT` shutdown.
- Add `EMBEDDED_WORKER` configuration (`embedded_worker: bool = True` default for local development and existing tests; `EMBEDDED_WORKER=false` for split API/worker deployments) so the HTTP API process acts purely as a control plane when embedded execution is disabled—enqueueing jobs and emitting PostgreSQL wake-up notifications without claiming queue items or running background worker reconciliation.
- Persist job progress snapshots to a PostgreSQL `job_events` table with monotonic `BIGSERIAL` event IDs and publish PostgreSQL `NOTIFY` signals (`kizoven_job_events` and `kizoven_job_queue`) inside transactions.
- Upgrade `GET /api/jobs/{job_id}/events` to emit SSE `id:` fields and stream cross-process updates from PostgreSQL via `LISTEN/NOTIFY` with polling fallback, supporting resumption via `Last-Event-ID` or `?after_event_id=<id>` while preserving per-event session and ownership authorization checks.

## Capabilities

### New Capabilities

- `durable-job-events`: PostgreSQL-backed append-only job event log, `LISTEN/NOTIFY` cross-process wake-up, and resumable authorized SSE streaming (`Last-Event-ID` / `after_event_id`).

### Modified Capabilities

- `job-runner-resilience`: Standalone worker process execution (`python -m app.worker`), `EMBEDDED_WORKER=false` API control-plane isolation, and cross-process PostgreSQL queue wake-up notifications.

## Impact

- Affected backend modules in `kizoven-api/`:
  - `app/config.py` (`embedded_worker`, `worker_poll_interval_sec`, `sse_poll_interval_sec`)
  - `app/storage/db.py` (`job_events` schema, `append_job_event`, `list_job_events`, `get_latest_job_event_id`, `pg_notify` on enqueue/event append, `LISTEN` helper)
  - `app/orchestrator/runner.py` (`embedded_worker` gating on API-triggered drain/wake-up, durable event recording inside `_broadcast`, standalone worker drain hook)
  - `app/main.py` (skip worker startup recovery, queue drain, and stale reconciliation loop when `EMBEDDED_WORKER=false`)
  - `app/worker.py` (new standalone worker process module runnable via `python -m app.worker`)
  - `app/api/routes.py` (`GET /api/jobs/{job_id}/events` durable cursor streaming + `Last-Event-ID`/`after_event_id` resumption)
  - `tests/` (unit and integration tests covering split API/worker isolation, standalone worker execution, durable `job_events`, cross-process SSE delivery, and `Last-Event-ID` replay)
- No breaking changes to existing HTTP API response shapes, auth/billing behavior, or default single-process development/test workflows (`embedded_worker=True` by default).
- No new external dependencies or services required (`D-005`, `D-007`).
