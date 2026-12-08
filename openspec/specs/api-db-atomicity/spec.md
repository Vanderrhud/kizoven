# api-db-atomicity Specification

## Purpose

Defines transactional row-locking and atomicity guarantees in `kizoven-api` for job deletion versus queueing, concurrent clip override patching, and atomic single-clip re-render submission.

## Requirements

### Requirement: Job Deletion and Enqueue Serialization

The system SHALL serialize job deletion against enqueue, cancellation, and clip re-render requests via an exclusive row lock on the job record, validate the job identifier before mutating state, reject deletion with HTTP 409 when active or rendering work exists, and delete the database record before removing storage artifacts.

#### Scenario: Concurrent delete waits for enqueue and rejects active job
- **WHEN** an enqueue or clip re-render transaction holds the job row lock and commits queued work while a `DELETE /api/jobs/{job_id}` request runs concurrently
- **THEN** the delete request waits for the lock, observes active queued/running state or active queue/rendering clip rows, rejects with HTTP 409 mentioning `cancel`, and leaves database and storage intact

#### Scenario: Enqueue or rerender after committed delete returns not found
- **WHEN** `DELETE /api/jobs/{job_id}` acquires the job row lock first and commits deletion of the job record
- **THEN** a concurrent enqueue, cancel, or single-clip re-render request observes no job record and returns HTTP 404 instead of failing with a foreign-key violation

#### Scenario: Active queue, rendering clip, or in-process run blocks deletion
- **WHEN** `DELETE /api/jobs/{job_id}` targets a job whose status is `queued` or `running`, has a `queued` or `claimed` queue row, has any clip in `render_status = 'rendering'`, or has an active in-process worker execution
- **THEN** the system rejects deletion with HTTP 409 without deleting database rows or storage artifacts

#### Scenario: Invalid identifier rejected before DB mutation and storage cleaned after DB delete
- **WHEN** `DELETE /api/jobs/{job_id}` receives an invalid `job_id` or completes database deletion of an inactive job
- **THEN** an invalid `job_id` fails immediately with HTTP 400 before touching database or storage, and a valid inactive job commits database deletion before calling storage cleanup

### Requirement: Locked and Narrow Clip Override Patching

The system MUST serialize `PATCH /api/jobs/{job_id}/clips/{clip_id}` under an exclusive row lock on the target clip record, merge only explicitly supplied override fields onto the latest committed overrides, validate merged overrides and trim bounds atomically, and update only `overrides` and `updated_at`.

#### Scenario: Concurrent disjoint clip edits preserve both changes
- **WHEN** two concurrent `PATCH /api/jobs/{job_id}/clips/{clip_id}` requests update disjoint override fields (such as `subtitle_preset` and `framing_mode`) on the same clip
- **THEN** PostgreSQL row locking serializes the transactions so the second request merges onto the committed output of the first and preserves both edits

#### Scenario: Patch never reverts concurrent render state transitions
- **WHEN** a clip transitions to `rendering`, `ready`, or `failed` concurrently between initial route context loading and the `PATCH` commit
- **THEN** the `PATCH` update writes only `overrides` and `updated_at` on the clip row and leaves `render_status` and `render_error` untouched

#### Scenario: Invalid merged overrides roll back cleanly
- **WHEN** merging supplied override fields onto the latest locked clip row produces invalid `ClipOverrides` or out-of-range trim bounds under `apply_clip_trim_overrides`
- **THEN** the transaction rolls back with no persisted changes and returns HTTP 400

#### Scenario: Plan-only clip without persisted row and missing targets
- **WHEN** `PATCH /api/jobs/{job_id}/clips/{clip_id}` targets a plan-only clip without a persisted `job_clips` row while the parent job exists, OR targets a missing or concurrently deleted job/clip
- **THEN** a plan-only clip with an existing parent job validates and returns `required_blocks` without failing, and a missing/deleted job or clip returns HTTP 404

### Requirement: Atomic Single-Clip Re-render State Transition and Enqueue

The system MUST execute single-clip re-render validation, `render_status = 'rendering'` transition, and `rerender_clip` queue insertion within a single transaction locking the job row before the clip row, using pre-loaded storage artifacts so state and queue changes commit or roll back together.

#### Scenario: Rerender commits state and queue row before broadcast and drain
- **WHEN** `POST /api/jobs/{job_id}/clips/{clip_id}/rerender` runs on a completed job with a persisted clip record
- **THEN** it pre-loads storage artifacts outside DB locks, locks `jobs` then `job_clips`, sets `render_status = 'rendering'` with cleared `render_error` and merged `overrides`, and inserts/deduplicates the `rerender_clip` queue row in one committed transaction before SSE broadcast and queue drain

#### Scenario: Failure inside rerender transaction leaves no stranded rendering clip
- **WHEN** start-block computation or queue insertion raises an error inside the re-render transaction
- **THEN** both the `job_clips` status/override update and `job_queue` insert roll back atomically so the clip is never stranded in `render_status = 'rendering'` without a queued item

#### Scenario: Non-completed parent job rejected under lock
- **WHEN** a job transitions away from `completed` concurrently before `rerender` commits
- **THEN** the locked `jobs` check rejects the request with HTTP 409 without mutating `job_clips` or inserting into `job_queue`

#### Scenario: Storage reads remain outside PostgreSQL row locks
- **WHEN** `POST /api/jobs/{job_id}/clips/{clip_id}/rerender` computes required downstream blocks
- **THEN** storage artifact reads complete before acquiring `FOR UPDATE` row locks, while override merging, trim validation, and start-block computation execute purely in memory inside the transaction
