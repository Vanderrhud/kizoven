# web-workbench Specification

## Purpose
Delivers a lightweight, zero-build Web UI workbench served directly by FastAPI so the user can create jobs, visualize all 6 Lego blocks and active adapters, execute blocks individually or sequentially, inspect JSON artifacts, and clean up disk space.

## Requirements

### Requirement: Lightweight zero-build Web UI served at root
The system SHALL serve the internal debug Web UI workbench at `GET /` using static HTML, CSS, and Vanilla JavaScript without requiring a Node.js build pipeline, displaying live system health including active database/storage/compute backend badges (`postgres`, `local`/`r2`, `local`/`e2b`), queue counters, and free disk space.

#### Scenario: Loading the workbench in a browser
- **WHEN** a user navigates to `/`
- **THEN** the browser renders the Auto-Clipper Workbench showing system health (backend mode badges, disk free space, active/queued worker status), the 6-block Lego pipeline catalog, the new job form with `job_config` controls, and the job list without console errors

### Requirement: Creating jobs from the Web UI
The internal developer debug Web UI (`static/`) SHALL provide a form allowing the developer to select `source_type` (external URL or `uploaded_media` with direct presigned R2 file upload, omitting legacy `local_file`), enter `source_uri` or upload a media file, choose `process_mode` (`Auto` or `Review`), `framing_mode` (`single_smart` or `fit_blur`), `subtitle_preset`, target clip duration range, and clip count, and submit it to create a job.

#### Scenario: Submitting a new job in the Web UI
- **WHEN** the developer enters an external video URL, selects a clip duration range preset and `job_config` options in the New Job form, and submits it
- **THEN** the UI calls `POST /api/jobs` with `min_clip_sec`, `max_clip_sec`, and `job_config`, adds the new job to the job list, and displays the selected presets and live status in the detail panel

#### Scenario: Uploading a media file directly via presigned URL in the debug workbench
- **WHEN** the developer selects `uploaded_media` in the Web UI, chooses a video file, and submits the form
- **THEN** the UI creates the job, obtains a presigned upload URL from `POST /api/jobs/{job_id}/upload-url`, uploads the file directly to storage, and updates the job detail panel

### Requirement: Interactive 6-block Lego pipeline panel and JSON artifact inspector
The Web UI SHALL display the selected job's 6 Lego blocks in order with status badges, per-block `Run` buttons, a `Run All (Dry Run / Pipeline)` button, a formatted JSON inspector to view each block's output artifact, and on-demand inspection of `04_clips_raw.json` `skipped_clips` (with technical failure reasons) inside the Block 4 (`clip_fetcher`) card without altering public `GET /api/jobs` or `GET /api/jobs/{job_id}` payloads.

#### Scenario: Running a block and inspecting its JSON output
- **WHEN** the user clicks `Run` on Block 1 (`ingestor`) for a selected job
- **THEN** the UI invokes `POST /api/jobs/{job_id}/run/ingestor`, updates Block 1's badge to `completed`, and allows clicking `Inspect 01_meta.json` to display the formatted JSON artifact in the inspector panel

#### Scenario: Displaying `skipped_clips` diagnostics on-demand in Block 4 of the debug workbench
- **WHEN** the developer selects a job whose artifacts include `04_clips_raw.json` containing one or more `skipped_clips`
- **THEN** the debug workbench fetches `GET /api/jobs/{job_id}/artifacts/04_clips_raw.json` on-demand and displays each skipped `clip_id` and technical `reason` inside the Block 4 (`clip_fetcher`) card while public job API responses remain free of `skipped_clips`

#### Scenario: Deleting a job to reclaim disk space
- **WHEN** the user clicks `Delete Job` on an idle job and confirms
- **THEN** the UI invokes `DELETE /api/jobs/{job_id}`, removes the job from the list, and refreshes the displayed free disk space

### Requirement: Rendered vertical clips video preview and download gallery
When the selected job reaches `awaiting_selection` (Review Mode) or `completed`, the Web UI SHALL display an interactive Review Mode clip selection panel (when `status == "awaiting_selection"`) and a Rendered Clips gallery showing each clip's curated metadata (`title`, `virality_score`, `hook`, `reason`, `social_caption`, `hashtags`), an HTML5 `<video controls>` player, and download links for `.mp4` and `.ass`.

#### Scenario: Previewing and downloading rendered clips in the Web UI
- **WHEN** Block 6 completes for the selected job and produces `output/clip_01.mp4` and `output/clip_01.ass`
- **THEN** the Web UI renders a video card for `clip_01` displaying its curated metadata (`title`, `virality_score`, `hook`, `reason`, `social_caption`, `hashtags`), a playable `<video>` element pointing to `/api/jobs/{job_id}/artifacts/output/clip_01.mp4`, and download links for `.mp4` and `.ass`

#### Scenario: Selecting shortlisted clips in Review Mode from the debug workbench
- **WHEN** a job with `process_mode: "review"` pauses at `status: "awaiting_selection"` after Block 3
- **THEN** the Web UI displays the curated candidate clips from `03_clips_plan.json` with checkboxes and a confirm button that calls `POST /api/jobs/{job_id}/select-clips` to resume Blocks 4 through 6

### Requirement: Non-blocking Run All in the developer UI
The developer Web UI SHALL start `Run All` through the non-blocking enqueue path and follow progress via live job events, so the page stays interactive while a job is processing.

#### Scenario: Starting Run All on a long job
- **WHEN** the developer clicks `Run All`
- **THEN** the request returns immediately with the queued job and block statuses update live without the page being blocked

### Requirement: Cancel stays usable while a job is processing
The developer Web UI SHALL keep the `Cancel` action enabled for any queued or running job, and SHALL reflect the resulting `cancelled` state without showing a server error.

#### Scenario: Cancelling a running job from the developer UI
- **WHEN** the developer clicks `Cancel` while the job is running
- **THEN** the job shows `cancelled` and a success toast is displayed
