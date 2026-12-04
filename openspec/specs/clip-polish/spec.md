# clip-polish Specification

## Purpose
Exposes non-destructive per-clip polish endpoints (`GET /editor`, `PATCH`, `POST /rerender`) for fine-tuning subtitles, framing, output resolution, and outer multi-span trim bounds without re-running upstream transcription or LLM curation.

## Requirements

### Requirement: Clip editor payload endpoint (`GET /api/jobs/{job_id}/clips/{clip_id}/editor`)
The system SHALL expose `GET /api/jobs/{job_id}/clips/{clip_id}/editor` returning clip summary metadata, effective polish settings and active `overrides`, global-timestamp-anchored `clip_words` (`start_ms`, `end_ms`), 2–3 surrounding transcript context segments before and after the clip, valid multi-span trim bounds, `can_fast_rerender`, and optional `poster_url`. Clip summary rows returned by `GET /api/jobs/{job_id}` and `GET /api/clips` SHALL also expose nullable `poster_key`.

#### Scenario: Fetching clip editor data for a rendered clip
- **WHEN** a client requests `GET /api/jobs/{job_id}/clips/clip_01/editor` for a completed job whose `02_transcript.json` and `03_clips_plan.json` exist
- **THEN** the API returns HTTP `200` with clip metadata (`clip_id`, `title`, `hook`, `reason`, `virality_score`, `is_heatmap_peak`, `render_status`, `render_error`, `start`, `end`, `spans`, `duration_sec`, `video_url`, `updated_at`), `clip_words` (`start_ms`, `end_ms`, `clip_start_sec`, `clip_end_sec`, `orig_word`, `text`), `context_before`/`context_after`, trim bounds (`source_duration_sec`, `min_trim_start_sec`, `max_trim_start_sec`, `min_trim_end_sec`, `max_trim_end_sec`), and `can_fast_rerender: true` when `clips_raw/clip_01.mp4` exists

#### Scenario: Fetching clip editor data and summary for a clip with a poster
- **WHEN** a client requests `GET /api/jobs/{job_id}/clips/clip_01/editor`, `GET /api/jobs/{job_id}`, or `GET /api/clips` for a clip rendered with a poster (`output/clip_01.jpg`)
- **THEN** `GET /editor` returns `poster_url` pointing to `/api/jobs/{job_id}/artifacts/output/clip_01.jpg` alongside all existing editor fields
- **AND** clip summary objects include the persisted `poster_key` (`outputs/jobs/{job_id}/output/clip_01.jpg` in R2 mode or `output/clip_01.jpg` in local mode)

#### Scenario: Fetching clip editor data and summary for a legacy clip without a poster
- **WHEN** a client requests `GET /api/jobs/{job_id}/clips/clip_01/editor` or `GET /api/jobs/{job_id}` for an older clip whose `poster_key` is `null`
- **THEN** `GET /editor` returns `poster_url: null` and summary objects return `poster_key: null` without error

#### Scenario: Requesting editor data for a non-existent clip
- **WHEN** a client requests `GET /api/jobs/{job_id}/clips/clip_99/editor` where `clip_99` does not exist on the job
- **THEN** the API returns HTTP `404`

### Requirement: Saving clip polish overrides and computing minimal required blocks (`PATCH /api/jobs/{job_id}/clips/{clip_id}`)
The system SHALL expose `PATCH /api/jobs/{job_id}/clips/{clip_id}` to validate and persist `ClipOverrides` into `job_clips.overrides` without triggering rendering, enforcing multi-span safe trim bounds (`0.0 <= trim_start_sec <= spans[0].end - 1.0` and `spans[-1].start + 1.0 <= trim_end_sec <= source_duration_sec`), and returning the saved `overrides` together with `required_blocks`.

#### Scenario: Saving a subtitle preset or word edit override
- **WHEN** a client sends `PATCH /api/jobs/{job_id}/clips/clip_01` changing only `subtitle_preset` or `word_edits` while `clips_raw/clip_01.mp4` exists
- **THEN** the API persists `overrides` in PostgreSQL and returns HTTP `200` with `required_blocks: ["renderer"]`

#### Scenario: Saving a framing mode change
- **WHEN** a client sends `PATCH /api/jobs/{job_id}/clips/clip_01` changing `framing_mode` from `single_smart` to `fit_blur` while `clips_raw/clip_01.mp4` exists
- **THEN** the API persists `overrides` and returns HTTP `200` with `required_blocks: ["reframer", "renderer"]`

#### Scenario: Rejecting invalid trim bounds on a multi-span clip
- **WHEN** a client sends `PATCH /api/jobs/{job_id}/clips/clip_01` with `trim_start_sec >= spans[0].end - 1.0` or `trim_end_sec <= spans[-1].start + 1.0`
- **THEN** the API rejects the request with HTTP `400` or `422` without modifying stored overrides

### Requirement: Asynchronous single-clip minimal re-render (`POST /api/jobs/{job_id}/clips/{clip_id}/rerender`)
The system SHALL expose `POST /api/jobs/{job_id}/clips/{clip_id}/rerender` accepting optional `ClipOverrides`, setting only that clip's `render_status` to `"rendering"` while keeping `jobs.status == "completed"`, enqueuing minimal-block execution (`202 Accepted`), streaming updates via SSE until all clips settle, and preserving sibling clips untouched.

#### Scenario: Fast single-clip re-render for subtitle style and word typo fix
- **WHEN** a client posts `POST /api/jobs/{job_id}/clips/clip_02/rerender` with updated `subtitle_preset` and `word_edits` on a completed job with 3 clips (`clip_01`, `clip_02`, `clip_03`)
- **THEN** the API returns HTTP `202 Accepted` with `jobs.status == "completed"` and `clip_02.render_status == "rendering"`, runs only Block 6 (`renderer`) for `clip_02`, keeps `GET /api/jobs/{job_id}/events` open until `clip_02` settles, updates `clip_02` (`render_status: "ready"`, fresh `updated_at`), and leaves `clip_01` and `clip_03` completely intact in PostgreSQL and `06_render_manifest.json`

#### Scenario: Isolating a failed single-clip re-render from sibling clips
- **WHEN** a single-clip re-render for `clip_02` fails during execution
- **THEN** the system sets `clip_02.render_status = "failed"` and records `clip_02.render_error` with a human-readable message, while `jobs.status` remains `"completed"` and sibling clips remain `"ready"`
