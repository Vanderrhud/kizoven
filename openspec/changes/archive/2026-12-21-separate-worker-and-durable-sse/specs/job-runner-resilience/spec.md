# Spec Delta

## ADDED Requirements

### Requirement: Control-Plane Isolation When Embedded Worker Is Disabled

The backend MUST provide an `EMBEDDED_WORKER` configuration flag (defaulting to `true` for backward-compatible single-process development and tests). When `EMBEDDED_WORKER=false`, the HTTP API process MUST act strictly as a control plane: enqueueing jobs and publishing PostgreSQL queue wake-up notifications without claiming queue items, executing background pipeline work, or running background worker startup recovery or stale lease reconciliation loops.

#### Scenario: API process with embedded worker disabled enqueues without claiming work

- **WHEN** the HTTP API application runs with `EMBEDDED_WORKER=false` and an authenticated user calls `POST /api/jobs/{job_id}/enqueue`, `POST /api/jobs/{job_id}/select-clips`, or `POST /api/jobs/{job_id}/clips/{clip_id}/rerender`
- **THEN** the API persists the queued item in `job_queue`, emits a PostgreSQL `NOTIFY` signal on `kizoven_job_queue`, returns the queued response, and leaves the queue item in `queued` status for an external worker to claim

#### Scenario: API lifespan with embedded worker disabled skips worker recovery loops

- **WHEN** the FastAPI application starts with `EMBEDDED_WORKER=false`
- **THEN** startup does not run worker startup recovery, background queue draining, or periodic stale-lease reconciliation in the HTTP API process

### Requirement: Standalone Worker Process Entrypoint and Graceful Shutdown

The backend MUST provide a standalone worker process runnable via `python -m app.worker` that performs lease-aware startup recovery, drains PostgreSQL `job_queue` items up to configured concurrency (waking immediately on `kizoven_job_queue` notifications with polling fallback), runs periodic stale-lease reconciliation and durable media cleanup sweeps, supports a deterministic `--once` mode for smoke testing, and shuts down cleanly on `SIGTERM` or `SIGINT`.

#### Scenario: Standalone worker claims and completes queued work independently of API process

- **WHEN** a job is enqueued by an API process running with `EMBEDDED_WORKER=false` and the standalone worker runs against the same PostgreSQL database and storage
- **THEN** the standalone worker claims the queued item with a PostgreSQL job lease, executes the pipeline, records durable `job_events`, and completes the queue item and job cleanly

#### Scenario: Standalone worker wakes promptly on PostgreSQL queue notification

- **WHEN** the standalone worker is idle and waiting for work with a longer poll fallback interval and a new item is enqueued via PostgreSQL
- **THEN** the `kizoven_job_queue` `NOTIFY` signal wakes the worker to claim the item without waiting for the full fallback poll interval

#### Scenario: Standalone worker shuts down cleanly on termination signal

- **WHEN** the standalone worker receives `SIGTERM` or `SIGINT`
- **THEN** it stops claiming new queue items, allows in-flight cleanup/shutdown steps to settle cleanly within shutdown handling, and closes its PostgreSQL connection pool before exiting
