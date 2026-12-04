# cloud-storage-and-compute Specification

## Purpose
Provides pluggable object storage (`local` filesystem and Cloudflare `r2` S3-compatible bucket with presigned URLs and TTL auto-cleanup) and pluggable media compute execution (`local` host process and `e2b` cloud sandbox with `1 Job = 1 Sandbox` dynamic `N`-clip batching and active sandbox concurrency limits).

## Requirements

### Requirement: Pluggable storage backend selection (`local` and `r2`)
The system SHALL provide a `StorageAdapter` (`STORAGE_BACKEND=local` or `r2`) supporting file and in-memory JSON read/write, existence checks, cached artifact listing, and presigned URLs, operating with a `0 Byte` local `jobs/` footprint on the VPS when `r2` mode is active.

#### Scenario: Storing and retrieving job artifacts in `local` mode
- **WHEN** `STORAGE_BACKEND=local` is configured and a block writes or reads a job artifact (`01_meta.json`, `clips_raw/clip_01.mp4`, or `output/clip_01.mp4`)
- **THEN** the storage layer persists and serves the file directly under `jobs/<job_id>/` on the local filesystem

#### Scenario: Operating with zero local disk footprint and cached artifact listing in `r2` mode
- **WHEN** `STORAGE_BACKEND=r2` is active and artifacts are saved or inspected via `read_json`, `write_json`, or `list_files`
- **THEN** `R2StorageAdapter` reads and writes objects directly in Cloudflare R2 without creating `jobs/<job_id>/` on the VPS disk and serves repeated `list_files(job_id)` calls from its in-memory cache without redundant `list_objects_v2` requests

#### Scenario: Generating presigned upload and download URLs in `r2` mode
- **WHEN** `STORAGE_BACKEND=r2` is configured with valid R2 credentials and a client requests a direct upload URL for `temp/jobs/<job_id>/input.mp4` or a playback URL for `outputs/jobs/<job_id>/output/clip_01.mp4`
- **THEN** the storage layer returns a time-limited S3-compatible presigned URL scoped strictly to that object key inside the configured R2 bucket

#### Scenario: Failing fast on missing R2 credentials when `r2` mode is active
- **WHEN** `STORAGE_BACKEND=r2` is selected but required R2 configuration (`R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, or `R2_BUCKET_NAME`) is empty
- **THEN** the storage layer raises a clear configuration error identifying the missing setting before attempting network I/O

### Requirement: Automatic cleanup of temporary artifacts and expired outputs
The system SHALL purge intermediate extraction audio (`01_audio.mp3`) after Block 6 (`renderer`) completes while retaining `clips_raw/` (and uploaded media source files) under `temp/jobs/<job_id>/` until Cloudflare R2 Object Lifecycle / TTL expiration (`expires_at` / `output_retention_hours`) so post-render single-clip polish re-renders can run without re-downloading source media; explicit job deletion SHALL still remove all `temp/jobs/<job_id>/` and `outputs/jobs/<job_id>/` objects.

#### Scenario: Purging temporary raw clips after Block 6 completes
- **WHEN** a job completes Block 6 (`renderer`) and its final outputs are persisted
- **THEN** the storage layer deletes `01_audio.mp3` under `temp/jobs/<job_id>/` (and deletes each `clips_raw/clip_XX.mp4` inside the ephemeral sandbox disk after upload) while preserving `clips_raw/clip_XX.mp4` (and `input.*` for `uploaded_media` jobs) in remote/persistent storage until TTL expiration alongside `outputs/jobs/<job_id>/`

#### Scenario: Cleaning up expired job outputs past 72-hour retention
- **WHEN** the on-demand storage cleaner or Cloudflare R2 Object Lifecycle Rule runs for objects older than the configured output retention TTL (`expires_at` / default `72` hours)
- **THEN** expired temporary and output media objects are removed from storage while keeping lightweight job metadata records intact

#### Scenario: Cleaning up all temporary and output objects on explicit job deletion
- **WHEN** a user deletes a job via `DELETE /api/jobs/{job_id}`
- **THEN** the storage layer removes all objects under both `temp/jobs/<job_id>/` and `outputs/jobs/<job_id>/`

### Requirement: Pluggable media compute backend (`local` and `e2b`) with `1 Job = 1 Sandbox`
The system SHALL provide a `ComputeAdapter` (`local` or `e2b`) that in `e2b` mode executes pipeline blocks sequentially inside one E2B Sandbox VM (`sbx.commands.run`), tracks handles per `job_id`, calls `sbx.kill()` immediately on `cancel_job(job_id)`, scales both sandbox lifetime and `block_timeout` from `target_max_clips`, and forwards `target_clip_id` and `clip_overrides` for single-clip re-renders.

#### Scenario: Executing Blocks 2 and 3 on the control-plane VPS at zero sandbox cost
- **WHEN** `COMPUTE_BACKEND=e2b` is active and a job with `process_mode: "review"` finishes Block 3 (`curator`) and enters `awaiting_selection`
- **THEN** the compute adapter syncs `01_meta.json`, `02_transcript.json`, and `03_clips_plan.json` to R2 and releases the E2B sandbox so zero sandbox cost is incurred while waiting for user clip selection

#### Scenario: Executing Blocks 4, 5, and 6 for `N` clips inside a single E2B sandbox session
- **WHEN** `COMPUTE_BACKEND=e2b` is active and a job runs its pipeline blocks (Blocks 1 through 6 in `auto` mode, or Blocks 4 through 6 upon resuming from `review` mode) for `N` primary clips
- **THEN** the compute adapter provisions one E2B sandbox, injects the `app/` code bundle into `/tmp/autoclipper`, executes each block sequentially via `sbx.commands.run` with real-time per-block state updates and dirty-tracked artifact uploads to R2, scales both sandbox timeout and subsequent command `block_timeout` dynamically for `N` primary clips, and terminates the sandbox via `sbx.kill()` in a `finally` block

#### Scenario: Enforcing maximum concurrent E2B sandboxes across 100 simultaneous jobs
- **WHEN** multiple jobs are queued concurrently and active E2B sandboxes reach `MAX_ACTIVE_SANDBOXES` (default `18`, below the 20-sandbox Hobby limit)
- **THEN** additional jobs remain in `queued` state in the PostgreSQL queue until an active sandbox finishes and releases a slot, preventing E2B concurrency rate-limit failures

#### Scenario: Immediately terminating an active E2B sandbox when a job is cancelled mid-block
- **WHEN** `COMPUTE_BACKEND=e2b` is active, a sandbox is currently executing a block for `job_id`, and `POST /api/jobs/{job_id}/cancel` is called
- **THEN** `ComputeAdapter.cancel_job(job_id)` immediately invokes `sbx.kill()` on the active sandbox handle for that `job_id` instead of waiting for the running block to finish

#### Scenario: Forwarding single-clip polish context into the E2B sandbox worker
- **WHEN** a single-clip re-render runs in `e2b` mode for `target_clip_id="clip_02"` with `ClipOverrides`
- **THEN** the compute adapter injects `AUTOCLIPPER_TARGET_CLIP_ID` and `AUTOCLIPPER_CLIP_OVERRIDES_JSON` into the sandbox invocation and pulls only the prerequisites required for `clip_02`

### Requirement: Dynamic external media acquisition switch (`FETCHER_EXECUTION_MODE`)
The system SHALL support `FETCHER_EXECUTION_MODE` (`auto`, `sandbox`, `vps`) so external URL `yt-dlp` runs 100% in E2B Sandbox when `sandbox` or `YTDLP_PROXY` is set (mandatory for Go-Live SaaS), and in pre-launch `auto` mode falls back via an ephemeral `/tmp` R2 upload under a single-concurrency VPS lock (with Smart Source Cache disabled on VPS) on anti-bot, HTTP 403, or `Requested format is not available`.

#### Scenario: Falling back to clean VPS IP via ephemeral `/tmp` when E2B hits a bot block in `auto` mode
- **WHEN** `FETCHER_EXECUTION_MODE=auto` and `YTDLP_PROXY` is empty, and an external URL `yt-dlp` block inside E2B fails completely with `Sign in to confirm you're not a bot`, HTTP 403, or `Requested format is not available`
- **THEN** the compute adapter acquires the single-concurrency VPS fallback lock, disables Smart Source Cache on VPS, fetches via an ephemeral `/tmp` directory, uploads to `temp/jobs/<job_id>/` in R2, deletes `/tmp` immediately (`0 Byte` left on VPS), and continues processing inside the E2B Sandbox

#### Scenario: Disabling VPS fallback completely in production `sandbox` mode
- **WHEN** `FETCHER_EXECUTION_MODE=sandbox` (or `YTDLP_PROXY` is non-empty) and an external URL block fails inside E2B
- **THEN** the compute adapter propagates the error without invoking ephemeral VPS fetch
