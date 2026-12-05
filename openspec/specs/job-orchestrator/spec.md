# job-orchestrator Specification

## Purpose
Provides PostgreSQL-backed job persistence, transactional async job queue with `SKIP LOCKED`, SSE progress streaming, per-user concurrency guard, artifact inspection/serving APIs, and disk-safe workspace cleanup.

## Requirements

### Requirement: Job creation and persistence in PostgreSQL
The system SHALL persist jobs, per-block execution states, queue entries, and rendered clip summaries in PostgreSQL using a configurable connection pool (`DB_POOL_MIN`..`DB_POOL_MAX`), supporting job creation via `POST /api/jobs` with `source_type`, `source_uri`, optional `title`, optional `user_id`, `expires_at` retention timestamp, and `job_config` without creating a local `jobs/<job_id>/` directory when `STORAGE_BACKEND=r2`.

#### Scenario: Creating a valid job via API
- **WHEN** a client sends `POST /api/jobs` with `{"source_type": "youtube_url", "source_uri": "https://www.youtube.com/watch?v=example", "user_id": "user_123", "job_config": {"process_mode": "review", "framing_mode": "fit_blur"}}`
- **THEN** the API returns HTTP `201` with the created job record (`status: "created"`, `user_id: "user_123"`, and `expires_at`), persists the normalized `job_config` JSON and 6 `pending` block rows in PostgreSQL, and creates zero local directories under `jobs/` on the VPS disk when `STORAGE_BACKEND=r2`

#### Scenario: Rejecting invalid job input
- **WHEN** a client sends `POST /api/jobs` with an empty `source_uri` or unsupported `source_type`
- **THEN** the API returns HTTP `422` without creating a database row or workspace directory

### Requirement: Listing and retrieving jobs with per-block status
The system SHALL expose `GET /api/jobs` (supporting optional `?user_id=<id>` filtering and ordered newest first) and `GET /api/jobs/{job_id}` returning job metadata, `expires_at`, telemetry, per-block statuses, available artifact filenames from the storage cache, and persisted `job_clips` summaries.

#### Scenario: Fetching an existing job
- **WHEN** a client sends `GET /api/jobs/{job_id}` for an existing job
- **THEN** the API returns HTTP `200` with the job record, all 6 block states, cached artifact filenames, and any persisted `job_clips` rows

#### Scenario: Fetching a non-existent job
- **WHEN** a client sends `GET /api/jobs/{job_id}` with an unknown `job_id`
- **THEN** the API returns HTTP `404`

#### Scenario: Filtering jobs by `user_id`
- **WHEN** a client sends `GET /api/jobs?user_id=user_alpha`
- **THEN** the API returns HTTP `200` containing only jobs belonging to `user_alpha` ordered by `created_at DESC`

### Requirement: Single-concurrency block execution with stub adapters
The system SHALL expose `POST /api/jobs/{job_id}/run/{block_name}` (for single-block execution) and `POST /api/jobs/{job_id}/run-all` (for sequential execution), enforcing a single active execution lock so heavy jobs cannot overload the VPS.

#### Scenario: Running a single stubbed block
- **WHEN** a client triggers `POST /api/jobs/{job_id}/run/ingestor` while no other block execution is active
- **THEN** the orchestrator executes the active `ingestor` adapter (stub in this foundation release), validates and saves `01_meta.json`, updates block status to `completed`, and returns HTTP `200` with the updated job state

#### Scenario: Rejecting concurrent execution while busy
- **WHEN** a client triggers a block run while another block run currently holds the execution lock
- **THEN** the API returns HTTP `409 Conflict` indicating the worker is busy

#### Scenario: Failing gracefully on missing prerequisite artifact
- **WHEN** a client triggers a downstream block (e.g., `curator`) before its required upstream artifact (`02_transcript.json`) exists
- **THEN** the API returns HTTP `400` describing the missing prerequisite artifact and leaves upstream artifacts untouched

### Requirement: Artifact inspection and media serving
The system SHALL expose `GET /api/jobs/{job_id}/artifacts/{artifact_name}` to serve `.json` artifacts directly from storage in RAM (`JSONResponse`) and `.mp4`/`.ass` artifacts via an HTTP `307 Temporary Redirect` to a presigned R2 download URL when `STORAGE_BACKEND=r2` (or `FileResponse` when `STORAGE_BACKEND=local`), without downloading R2 files onto the VPS disk.

#### Scenario: Reading an existing JSON artifact
- **WHEN** a client requests `GET /api/jobs/{job_id}/artifacts/01_meta.json` after Block 1 completes
- **THEN** the API reads the JSON bytes from storage in memory and returns HTTP `200` with the validated JSON payload while writing zero files to the VPS filesystem in `r2` mode

#### Scenario: Redirecting media playback to presigned R2 URL in `r2` mode
- **WHEN** `STORAGE_BACKEND=r2` is active and a client requests `GET /api/jobs/{job_id}/artifacts/output/clip_01.mp4`
- **THEN** the API returns HTTP `307 Temporary Redirect` with `Location` set to the presigned R2 download URL for `outputs/jobs/<job_id>/output/clip_01.mp4`

#### Scenario: Blocking path traversal in artifact names
- **WHEN** a client requests an artifact path containing `..` or absolute paths
- **THEN** the API rejects the request with HTTP `400` or `404`

### Requirement: Disk-safe workspace cleanup and system health reporting
The system SHALL expose `GET /api/health` (reporting status, database backend, storage backend, compute backend, active/max sandboxes, disk free space, and busy/queue metrics) and `DELETE /api/jobs/{job_id}` (removing local and remote storage artifacts and deleting the job record, while rejecting deletion with HTTP `409 Conflict` if the job is currently `queued` or `running` in PostgreSQL or if a synchronous worker lock is held).

#### Scenario: Checking system health
- **WHEN** a client requests `GET /api/health`
- **THEN** the API returns HTTP `200` with `status: "ok"`, `db_backend`, `storage_backend`, `compute_backend`, `active_jobs`, `queued_jobs`, `disk_free_mb`, `busy` boolean, and `blocks_registered`

#### Scenario: Cleaning up a job workspace
- **WHEN** a client sends `DELETE /api/jobs/{job_id}` for an idle job (status `created`, `completed`, `failed`, `cancelled`, or `awaiting_selection`)
- **THEN** the system deletes the job's artifacts via `StorageAdapter`, removes the job from the database, and returns HTTP `200`

#### Scenario: Rejecting deletion of a queued or running async job
- **WHEN** a client sends `DELETE /api/jobs/{job_id}` while the job's status in PostgreSQL is `queued` or `running`
- **THEN** the API rejects the request with HTTP `409 Conflict` instructing the caller to cancel the job before deleting it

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

### Requirement: Real-time job progress streaming via Server-Sent Events (SSE)
The system SHALL expose `GET /api/jobs/{job_id}/events` streaming Server-Sent Events (`text/event-stream`) whenever the job's status, queue position, or per-block states change, closing cleanly once the job reaches a terminal state (`completed`, `failed`, or `cancelled`).

#### Scenario: Streaming job status transitions over SSE
- **WHEN** a client connects to `GET /api/jobs/{job_id}/events` for an existing job
- **THEN** the endpoint immediately emits an initial `job_update` SSE event with the current job snapshot and emits subsequent `job_update` events on state transitions until a terminal state is reached

### Requirement: Per-user active job concurrency limit (`1 User = 1 Active Job`) and anti-duplicate guard
When a job has a non-null `user_id`, the orchestrator SHALL reject any new execution or enqueue request (`POST /api/jobs/{job_id}/enqueue`, `run-all`, or `run/{block}`) with HTTP `409 Conflict` if that `user_id` already has another job in `queued` or `running` state, and SHALL prevent duplicate concurrent submissions for the same `(user_id, source_uri)`.

#### Scenario: Rejecting a second concurrent active job for the same `user_id`
- **WHEN** `user_123` already has a job in `queued` or `running` status and sends `POST /api/jobs/{second_job_id}/enqueue` for another job owned by `user_123`
- **THEN** the API rejects the request with HTTP `409 Conflict` and a message stating that the user already has an active job in progress

### Requirement: Fast history `job_clips` PostgreSQL summary table and provider-neutral telemetry
Upon completion of Block 6 (`renderer`), the orchestrator SHALL persist summary rows per rendered clip into PostgreSQL `job_clips` (metadata, keys, `reason`, `is_heatmap_peak`, `overrides`, `render_status`, `render_error`, `updated_at`), support single-clip `upsert_job_clip()` without deleting sibling clips, and record provider-neutral execution telemetry (`duration_ms`, compute/STT/LLM metadata).

#### Scenario: Persisting `job_clips` rows and telemetry when Block 6 finishes
- **WHEN** a job completes Block 6 (`renderer`) producing two rendered clips where `01_meta.json` contains a `HeatmapPeak` overlapping `clip_01` but not `clip_02`
- **THEN** the orchestrator persists two summary rows into `job_clips` in PostgreSQL (including `reason`, `is_heatmap_peak: true` for `clip_01`, `is_heatmap_peak: false` for `clip_02`, `render_status: "ready"`, and `updated_at`) and records per-block `duration_ms` and active provider telemetry so user clip history can be queried directly from PostgreSQL without reading JSON files from R2

#### Scenario: Upserting a single clip row without deleting sibling clips
- **WHEN** a single-clip re-render updates `clip_02` on a job that also owns `clip_01` and `clip_03`
- **THEN** the repository upserts only `clip_02` in `job_clips` while keeping `clip_01` and `clip_03` untouched

### Requirement: Cross-Origin Resource Sharing (CORS) for decoupled web frontend
The FastAPI application SHALL configure `CORSMiddleware` using a configurable `CORS_ALLOW_ORIGINS` setting so allowed frontend origins, such as the `kizoven-app` origin, can call REST endpoints and subscribe to SSE streams cross-origin.

#### Scenario: Handling a browser CORS preflight request from an allowed origin
- **WHEN** a browser sends an `OPTIONS /api/probe` preflight request with `Origin` matching an entry in `CORS_ALLOW_ORIGINS`
- **THEN** the API responds with appropriate `Access-Control-Allow-Origin` and `Access-Control-Allow-Methods` headers

### Requirement: Structured human-readable error mapping
When a block, job, or single-clip re-render fails, the orchestrator SHALL derive a structured `error_code` and human-readable `user_message` alongside the raw technical `error_message` (for internal debugging) and expose them on job/block/clip responses.

#### Scenario: Mapping a raw technical failure to a user-friendly message
- **WHEN** Block 1 fails due to an active livestream, private/unavailable video, duration out of bounds, unsafe SSRF URL, or audio-only upload
- **THEN** the job response includes both the raw `error_message` and a clear `error_code` + `user_message` suitable for display in a creator-facing UI

### Requirement: Source-level duplicate submission guard
`POST /api/jobs` SHALL NOT create a second job when another job with the same normalized `source_uri` is still active (`created` within the last 10 minutes, `queued`, `running`, or `awaiting_selection`), regardless of whether `user_id` is provided. It SHALL instead return the existing job with HTTP `200` and `deduplicated: true`.

**Implementation gap (verified):** The current backend does not meet this requirement. `routes.py` first applies a same-user `409` guard; `db.py` limits it to `queued`, `running`, or `awaiting_selection` jobs, plus `created` jobs within 15 seconds. If that guard does not match, the route's lookup uses a 600-second window for `created` jobs, but only within the same `user_id` (or the anonymous `user_id IS NULL` scope). Consequently, a same-user `created` duplicate within 15 seconds gets `409` rather than the required `200`; from after 15 seconds through 600 seconds it can get `200` with `deduplicated: true`; another user's matching job is not returned by the lookup and can result in a new `201`. These are implemented intervals and scoping, not replacements for the normative 10-minute, cross-user, HTTP 200 requirement above. See [route](../../kizoven-api/app/api/routes.py#L262-L279) and [repository](../../kizoven-api/app/storage/db.py#L433-L508).

#### Scenario: Repeated submission of the same URL
- **WHEN** a client submits a normalized `source_uri` matching a job in `queued`, `running`, or `awaiting_selection` state, or a `created` job from within the last 10 minutes, regardless of `user_id`
- **THEN** the second request returns the matching job's snapshot with HTTP `200` and `deduplicated: true`, without creating a job row

#### Scenario: Same URL after the previous job reached a terminal state
- **WHEN** the previous job for that `source_uri` is `completed`, `failed`, or `cancelled`
- **THEN** a new job is created normally with `201`

### Requirement: Cancellation never surfaces as a server error
Cancelling a job SHALL release the global execution slot and SHALL cause any in-flight `run-all` or queued execution of that job to end as a normal `cancelled` outcome. The system SHALL NOT return HTTP 500 for a job cancelled by the user.

#### Scenario: Cancelling while run-all is in flight
- **WHEN** `POST /api/jobs/{job_id}/cancel` is called while a synchronous `run-all` for that job is running
- **THEN** cancel returns `200`, the in-flight `run-all` returns the job in `cancelled` state (not 500), and `GET /api/health` reports the worker as not busy afterwards

### Requirement: Accurate active state and orphan reconciliation
Jobs that are `created` and were never enqueued SHALL NOT be reported as running or counted as active work. The system SHALL periodically reconcile `running` jobs, blocks, and `claimed` queue items that have no live worker, marking them `failed` with a clear reason, in addition to startup recovery.

#### Scenario: Orphaned running job without a live worker
- **WHEN** a job has remained `running` with no live worker or recent update beyond the reconciliation threshold
- **THEN** it is marked `failed` with reason "Interrupted" and its blocks and queue items are updated consistently

#### Scenario: Created job that was never started
- **WHEN** a job stays `created` without an enqueue
- **THEN** its snapshot status stays `created`, it is excluded from the busy and queue metrics reported by `GET /api/health`, and it is eligible for deletion without cancelling first
