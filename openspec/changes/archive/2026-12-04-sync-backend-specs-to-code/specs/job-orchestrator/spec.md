# Spec Delta

## MODIFIED Requirements

### Requirement: Transactional job queue with `SKIP LOCKED`, startup crash recovery, and cancellation
The system SHALL maintain a persistent `job_queue` table backed by PostgreSQL that dispatches queued work up to the configured concurrency limit (`MAX_ACTIVE_SANDBOXES`), recovers orphaned `running` jobs/blocks on application startup, and supports cancelling queued or running jobs via `POST /api/jobs/{job_id}/cancel`.

#### Scenario: Recovering orphaned running jobs on server startup
- **WHEN** the server starts up and finds jobs or blocks stuck in `running` state from an interrupted process
- **THEN** the startup recovery routine resets those orphaned jobs and blocks to `failed` with an explanatory recovery message (or re-queues eligible unclaimed queue entries) so no job remains permanently stuck in `running`

#### Scenario: Enqueueing multiple concurrent jobs without `409 Conflict` rejection
- **WHEN** clients trigger `POST /api/jobs/{job_id}/run-all?async_mode=true` (or queue mode) for multiple jobs concurrently
- **THEN** the orchestrator enqueues each job in `job_queue`, returns HTTP `202 Accepted` with the job's `queued` or `running` state and queue position, and dispatches jobs up to the configured worker/sandbox concurrency limit

#### Scenario: Cancelling a queued or running job
- **WHEN** a client sends `POST /api/jobs/{job_id}/cancel` for a job in `queued`, `running`, or `awaiting_selection` state
- **THEN** the system marks the job and any active queue entry as `cancelled`, signals any active worker/sandbox for that job to abort, and returns HTTP `200` with `status: "cancelled"`

## RENAMED Requirements

- FROM: `### Requirement: Job creation and persistence in SQLite`
- TO: `### Requirement: Job creation and persistence in PostgreSQL`
