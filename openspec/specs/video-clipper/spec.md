# video-clipper Specification

## Purpose
Defines the `/clipper` creation workbench and `/clipper/[projectId]` 3-phase project workspace wired to `kizoven-api` inside `kizoven-app`.

## Requirements

### Requirement: Video Clipper Creation Workbench and URL Handoff
The `/clipper` route SHALL accept optional `?url=...` handoff prefill, display an active-job notice banner when another project is running, support both URL links and video uploads with automatic Probe duration checks, expose concise creative options, and redirect to `/clipper/[projectId]` upon job enqueue.

#### Scenario: Creating a project from a handed-off URL
- **WHEN** a creator lands on `/clipper?url=https%3A%2F%2Fyoutube.com%2Fwatch%3Fv%3DdQw4w9WgXcQ` and clicks `Generate Clips`
- **THEN** `/clipper` prefills and probes the URL, creates and enqueues the job via `kizoven-api`, and navigates to `/clipper/[jobId]`

### Requirement: Animated 3-Phase Project Progress and Clip Shortlist
On `/clipper/[projectId]`, active jobs (`created`, `queued`, `running`, `in_progress`, `awaiting_selection`) SHALL subscribe to SSE job updates (`GET /api/jobs/{id}/events`) with polling fallback, render creator-friendly studio progress stages alongside `Cancel`, and display a highlight selection step when paused in `awaiting_selection`.

#### Scenario: Tracking live progress and cancelling a running job
- **WHEN** a creator views `/clipper/[projectId]` while a job is processing
- **THEN** live progress updates advance the studio rail automatically and clicking `Cancel` halts processing cleanly

### Requirement: Zero-Preload Clip Gallery and Quick Edit Drawer
When a project reaches `completed`, `/clipper/[projectId]` SHALL render clip cards with `360×640` poster JPG previews and zero `<video>` preload (`0 MB` MP4 downloaded until Play is tapped), direct MP4 download links, caption copy controls, `Delete Project`, and a Quick Edit slide-over drawer supporting trim bounds, style/framing/resolution overrides, transcript word edits, and clip updates (`Update clip`).

#### Scenario: Playing and quick-editing a finished clip without eager video preload
- **WHEN** a creator opens a completed `/clipper/[projectId]` page
- **THEN** poster JPGs appear first with zero `<video>` tags mounted until Play is clicked on a specific clip, and `Quick Edit` opens the slide-over editor drawer

### Requirement: Calm Error, Cancelled, and Missing Project Recovery
If a job fails, is cancelled, cannot be found (`404`), or has expired assets, `/clipper/[projectId]` SHALL render a clear non-technical status message with recovery links back to `/clipper` and `/`.

#### Scenario: Viewing a missing or failed project
- **WHEN** a user visits an unknown project ID or a failed job
- **THEN** `/clipper/[projectId]` shows a calm recovery state with `Try Again` (`/clipper`) and `Back to Home` (`/`) without throwing an unhandled crash
