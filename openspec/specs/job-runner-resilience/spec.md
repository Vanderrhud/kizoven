# job-runner-resilience Specification

## Purpose

Defines concurrency, slot reservation, queue dispatch, single-clip re-render serialization, failure state transition, and orphan recovery guarantees for the Kizoven Job Orchestrator and PostgreSQL queue.

## Requirements

### Requirement: Concurrent Single-Clip Rerender Override and Queue Serialization

The system MUST preserve committed `job_clips.overrides` on single-clip completion, deduplicate unclaimed per-clip queue entries per `(job_id, clip_id)` action, serialize job-wide items per `job_id`, serialize per-clip exports per `(job_id, clip_id)` with per-queue-item leases so sibling clips run in parallel up to `max_sandboxes`, and keep `render_status = 'rendering'` while another export for that clip is queued.

#### Scenario: Concurrent clip PATCH overrides survive rerender completion
- **WHEN** a `PATCH` request updates and commits `job_clips.overrides` while a single-clip export or re-render is already running on an earlier frozen revision
- **THEN** persisting the completed single-clip render summary updates media metadata and status without overwriting the newer committed `overrides`

#### Scenario: Follow-up rerender enqueues while identical action is claimed
- **WHEN** an earlier per-clip export or `rerender_clip` queue entry is already `claimed` and a follow-up re-render for the same clip is submitted
- **THEN** the system inserts a new `queued` entry for the follow-up request, while duplicate submissions against an unclaimed `queued` entry with the same action continue to deduplicate

#### Scenario: Per-job queue serialization prevents concurrent claims on one job
- **WHEN** a job already has a `claimed` job-wide item (such as analysis or `run_block`) and another `queued` item exists for the same `job_id` alongside queued items for other jobs
- **THEN** queue claiming skips the second item for the busy `job_id` until the job-wide `claimed` item completes while claiming items for other jobs up to `max_sandboxes`

#### Scenario: Sibling clip exports for one job run in parallel with per-clip serialization
- **WHEN** a job has two queued per-clip export items (`clip_01` and `clip_02`) alongside available worker capacity (`max_sandboxes >= 2`) and no job-wide item is claimed for that job
- **THEN** queue claiming claims both `clip_01` and `clip_02` concurrently with distinct per-queue-item leases while a second queued item for `clip_01` waits until `clip_01`'s active claim finishes

#### Scenario: Pending queued rerender keeps clip in rendering state until final run finishes
- **WHEN** an in-flight single-clip export or re-render finishes or fails while a newer `queued` export item for the same `(job_id, clip_id)` remains pending in `job_queue`
- **THEN** the clip row remains `render_status = 'rendering'` with `render_error = NULL` until the final queued export completes or fails

### Requirement: Queue Dispatcher Wake-Up After Synchronous Execution

The orchestrator MUST wake the background queue dispatcher after releasing its synchronous execution lock and unmarking the active job on both successful and failing synchronous `run_all` and `run_block` executions, while rejected calls that never acquire the lock MUST raise without mutating queue state.

#### Scenario: Queued job dispatches automatically after synchronous run_all completes
- **WHEN** a background job is enqueued while synchronous `run_all` holds the execution lock
- **THEN** releasing the lock upon `run_all` completion wakes the queue dispatcher so the queued job starts executing without waiting for another API call

#### Scenario: Queued job dispatches automatically after synchronous run_block completes or fails
- **WHEN** synchronous `run_block` completes or raises an error while another job is waiting in `job_queue`
- **THEN** the orchestrator unmarks the synchronous job, releases the lock, and wakes the queue dispatcher so the queued job is drained automatically

#### Scenario: Rejected synchronous execution calls raise immediately without queue corruption
- **WHEN** synchronous `run_all` or `run_block` is rejected before acquiring the lock due to `WorkerBusyError`, `UnknownBlockError`, `JobNotFoundError`, or `UserActiveJobLimitError`
- **THEN** the call raises the expected exception immediately without triggering queue claims or mutating queued items

### Requirement: Terminal Failure Handling for Queued Block Prerequisite Errors

When a queued non-rerender action fails before block execution begins—including queued `run_block` missing prerequisites—the orchestrator MUST mark the queue item `failed`, transition any targeted block and still-`queued` or `running` parent job to `failed`, and broadcast the updated snapshot, while preserving HTTP 400 non-mutating validation on synchronous `run_block`.

#### Scenario: Queued run_block prerequisite failure transitions job and block to failed
- **WHEN** a queued `run_block:curator` item runs without required `02_transcript.json` in storage
- **THEN** the queue item is marked `failed`, the `curator` block is marked `failed` with the missing-artifact error message, the parent job transitions from `queued` to `failed`, an updated snapshot is broadcast to SSE subscribers, and deletion or new user job submission is no longer blocked

#### Scenario: Queued unknown block or pre-execution error never leaves job stuck queued
- **WHEN** a queued `run_block:<unknown>` or other non-rerender queued action fails before entering block execution
- **THEN** the queue item is marked `failed` and any parent job still in `queued` or `running` transitions to `failed` and broadcasts via SSE

#### Scenario: Synchronous run_block missing prerequisites stays non-mutating HTTP 400
- **WHEN** `POST /api/jobs/{job_id}/run/curator` runs synchronously on a `created` job missing `02_transcript.json`
- **THEN** the endpoint returns HTTP 400 with the missing prerequisite detail and leaves the job status unchanged as `created`

### Requirement: Slot Reservation in Queue Drain Before Claiming

The queue dispatcher MUST synchronously reserve concurrency capacity before claiming each queue item, bounding claimed in-flight items plus synchronous runs and external compute sandboxes to `max_sandboxes` without double-counting active runner tasks or leaking reservations on empty queues, errors, or task cancellation.

#### Scenario: Backlog larger than max_sandboxes never over-claims queued items
- **WHEN** more jobs than `max_sandboxes` are queued and queue draining executes
- **THEN** only the available capacity up to `max_sandboxes` is claimed while excess items remain `queued` with preserved queue ordering and positions

#### Scenario: Reserved slots hand off to compute without double-counting and respect external capacity
- **WHEN** a claimed queue task enters compute execution, or external `active_sandboxes` / synchronous lock runs occupy capacity
- **THEN** an active runner task transitions its reservation into compute execution without counting twice against `max_sandboxes`, while external active sandboxes and locked synchronous runs reduce remaining drainable capacity accurately

#### Scenario: Reservations release cleanly on empty queues, claim errors, task completion, or pre-start cancellation
- **WHEN** `claim_next_queue_item` returns `None` or raises an exception, a dispatched task finishes or fails, or a spawned task is cancelled before entering compute
- **THEN** reserved slots release immediately without leaking capacity, and `is_busy` reflects reserved capacity accurately

### Requirement: Explicit Manifest Validation and Orphan Recovery for Rendering Clips

Single-clip re-render persistence MUST raise a descriptive error when `06_render_manifest.json` is missing, invalid, or omits the target clip, marking the clip `failed` (unless another re-render is queued) and failing the queue item; orphan crash recovery and stale reconciliation MUST also fail orphaned `rendering` clip rows that lack a pending `queued` re-render.

#### Scenario: Missing or invalid manifest during single-clip rerender marks clip and queue failed
- **WHEN** single-clip re-render finishes without a valid `06_render_manifest.json` or without an output entry for `target_clip_id`
- **THEN** persistence raises a descriptive error instead of silently succeeding, `job_clips.render_status` transitions to `failed` with `render_error` populated (unless a newer `queued` re-render exists), SSE broadcasts the updated failure snapshot, and the `job_queue` item is marked `failed`

#### Scenario: Crash recovery and stale reconciliation fail orphaned rendering clips
- **WHEN** `recover_orphaned_jobs` or `reconcile_stale_jobs` inspects jobs containing `job_clips` stuck in `render_status = 'rendering'` whose worker process died or timed out without a pending `queued` re-render for that clip
- **THEN** those orphaned `rendering` clip rows transition to `render_status = 'failed'` with a recovery `render_error` and stale reconciliation includes and broadcasts completed parent jobs whose stale `rendering` clips or `claimed` queue items were reconciled

#### Scenario: Recovery preserves rendering status when a newer queued rerender exists
- **WHEN** `recover_orphaned_jobs` or `reconcile_stale_jobs` encounters a `rendering` clip row that still has a matching pending `queued` `rerender_clip` item in `job_queue`
- **THEN** recovery preserves `render_status = 'rendering'` on that clip so the pending re-render can execute normally

### Requirement: PostgreSQL Job Leases and Heartbeat Renewal

Active queue executions MUST acquire a PostgreSQL-backed execution lease (`lease_token` and `lease_expires_at`) when claimed, periodically renew `lease_expires_at` via heartbeat while executing, and require matching `lease_token` ownership on terminal status updates.

#### Scenario: Claimed execution receives a unique lease token and expiration

- **WHEN** a queued job or re-render item is claimed from `job_queue`
- **THEN** PostgreSQL records a non-empty `lease_token` and a future `lease_expires_at` timestamp on the claimed execution record

#### Scenario: Active execution renews its lease heartbeat while running

- **WHEN** a claimed execution runs longer than the heartbeat renewal interval
- **THEN** the orchestrator extends `lease_expires_at` in PostgreSQL only while `lease_token` still matches the active lease

#### Scenario: Stale lease token cannot overwrite terminal job or queue state

- **WHEN** an older worker attempts to mark a queue item, block, or job completed or failed after its `lease_token` has been invalidated or replaced
- **THEN** PostgreSQL rejects the fenced write and leaves the newer execution state intact

### Requirement: Expiry-Only Crash Recovery

Startup recovery and periodic stale reconciliation MUST fail and settle refunds only for claimed or running executions whose PostgreSQL `lease_expires_at` has elapsed, rather than unconditionally failing all active jobs whenever an API instance starts.

#### Scenario: Freshly leased active job survives another process startup check

- **WHEN** `startup_recover` runs while another healthy execution holds a non-expired `lease_expires_at`
- **THEN** recovery leaves the healthy active job, its blocks, and its billing charges untouched

#### Scenario: Expired lease transitions to failed and triggers idempotent refund

- **WHEN** `startup_recover` or stale reconciliation inspects a claimed or running execution whose `lease_expires_at` is in the past
- **THEN** recovery marks the expired execution failed, transitions orphaned rendering clip rows without pending queued re-renders to failed, and settles unfinished credit refunds once

### Requirement: Attempt-Scoped Artifact Staging and Fenced Publication

Execution attempts MUST stage generated workspace artifacts under attempt-scoped staging paths and verify active lease ownership before promoting or publishing canonical manifests and outputs to storage, preventing an expired or superseded worker from overwriting newer artifacts.

#### Scenario: Superseded attempt is blocked from publishing canonical artifacts

- **WHEN** an execution attempt loses its PostgreSQL lease before publication completes
- **THEN** the attempt aborts manifest promotion and storage upload so previously committed or newer attempt outputs remain unmodified

#### Scenario: Active leased attempt publishes canonical artifacts cleanly

- **WHEN** an execution attempt still holds its valid `lease_token` at publication time
- **THEN** staged outputs are promoted and synced to canonical storage paths with media written before JSON manifests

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

### Requirement: Concurrency-Safe Shared Manifest Merging Across Parallel Clip Exports

When multiple clips of the same `job_id` execute Blocks 4–6 in parallel, attempt-scoped artifact staging and updates to shared job manifests (`04_clips_raw.json`, `04_crop_plan.json`, `06_render_manifest.json`) MUST be serialized per `job_id` and fenced against each export's active lease so parallel sibling clips never overwrite or drop each other's entries.

#### Scenario: Two sibling clips exporting concurrently both appear in published manifests

- **WHEN** `clip_01` and `clip_02` for the same `job_id` execute Blocks 4–6 concurrently and both succeed
- **THEN** `04_clips_raw.json`, `04_crop_plan.json`, and `06_render_manifest.json` contain valid entries for both `clip_01` and `clip_02` with neither clip clobbering the other
