# Spec Delta

## MODIFIED Requirements

### Requirement: Frame-accurate download window calculation
For each selected clip in `03_clips_plan.json`, the live clip fetcher SHALL clamp every span `[span.start, span.end]` in `clip.spans` strictly within `[0.0, meta.duration_sec]` (when `meta.duration_sec > 0`) and slice each span with frame-accurate boundaries (`buffer_start_sec == trim_start_sec` and `buffer_end_sec == trim_end_sec`, without a keyframe-shifting buffer) so `clips_raw/<clip_id>.mp4` starts at exact clip-local `0.000s`.

#### Scenario: Computing buffered bounds near start of video
- **WHEN** a curated clip has `start: 2.0`, `end: 35.0`, and `meta.duration_sec: 120.0`
- **THEN** the fetcher sets exact frame-accurate bounds `buffer_start_sec: 2.0`, `buffer_end_sec: 35.0`, `trim_start_sec: 2.0`, and `trim_end_sec: 35.0`

#### Scenario: Clamping buffered bounds strictly at end of video (EOF guard)
- **WHEN** a curated clip has `start: 100.0`, `end: 121.0`, and `meta.duration_sec: 120.0`
- **THEN** the fetcher clamps `buffer_end_sec: 120.0` and `trim_end_sec: 120.0` so the slice never exceeds `meta.duration_sec`

### Requirement: Selective clip fetching for Review Mode and `uploaded_media` slicing
When `ctx.job_config.selected_clip_ids` is non-empty (Review Mode), the live clip fetcher SHALL slice strictly the matching `clip_id` entries from `03_clips_plan.json` and SHALL NOT substitute unselected reserve candidates if a user-selected clip fails. When `01_meta.json` has `source_type: "uploaded_media"`, the live clip fetcher SHALL slice `[buffer_start_sec, buffer_end_sec]` via `ffmpeg` from the presigned R2 URL or resolved workspace media file into `clips_raw/<clip_id>.mp4`.

#### Scenario: Fetching only user-selected clips from Review Mode
- **WHEN** `03_clips_plan.json` contains `clip_01`, `clip_02`, and reserve `clip_03`, `ctx.job_config.selected_clip_ids` is `["clip_01", "clip_02"]`, and `clip_02` fails all recovery tiers
- **THEN** Block 4 records `clip_02` in `skipped_clips`, outputs only `clip_01` in `04_clips_raw.json`, and does NOT fetch unselected `clip_03`

#### Scenario: Slicing an `uploaded_media` clip segment via `ffmpeg`
- **WHEN** Block 4 runs on a job with `source_type: "uploaded_media"` and an uploaded video source
- **THEN** the adapter slices the frame-accurate segment via `ffmpeg` into `clips_raw/<clip_id>.mp4` and records it in `04_clips_raw.json`

## RENAMED Requirements

- FROM: `### Requirement: Keyframe-buffered download window calculation`
- TO: `### Requirement: Frame-accurate download window calculation`
