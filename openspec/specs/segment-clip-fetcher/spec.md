# segment-clip-fetcher Specification

## Purpose
Delivers live Block 4 (`clip_fetcher`) frame-accurate segment-only video slicing (without a keyframe-shifting buffer) across external URLs and `uploaded_media`, with E2B Smart Source Cache, Silent Reserve Pool replacement, and 3-tier self-healing.

## Requirements

### Requirement: Live Block 4 adapter registration
The system SHALL register `ytdlp_ffmpeg_clip_fetcher` (`mode: "live"`) as the default active adapter for Block 4 (`clip_fetcher`) while retaining `stub_clip_fetcher` (`mode: "stub"`) in the block's available adapters list.

#### Scenario: Querying Block 4 registration metadata
- **WHEN** a client requests `GET /api/blocks`
- **THEN** Block 4 (`clip_fetcher`) reports `active_adapter: "ytdlp_ffmpeg_clip_fetcher"` and `mode: "live"`
- **AND** `available_adapters` includes both `ytdlp_ffmpeg_clip_fetcher` and `stub_clip_fetcher`

### Requirement: Frame-accurate download window calculation
For each selected clip in `03_clips_plan.json`, the live clip fetcher SHALL clamp every span `[span.start, span.end]` in `clip.spans` strictly within `[0.0, meta.duration_sec]` (when `meta.duration_sec > 0`) and slice each span with frame-accurate boundaries (`buffer_start_sec == trim_start_sec` and `buffer_end_sec == trim_end_sec`, without a keyframe-shifting buffer) so `clips_raw/<clip_id>.mp4` starts at exact clip-local `0.000s`.

#### Scenario: Computing buffered bounds near start of video
- **WHEN** a curated clip has `start: 2.0`, `end: 35.0`, and `meta.duration_sec: 120.0`
- **THEN** the fetcher sets exact frame-accurate bounds `buffer_start_sec: 2.0`, `buffer_end_sec: 35.0`, `trim_start_sec: 2.0`, and `trim_end_sec: 35.0`

#### Scenario: Clamping buffered bounds strictly at end of video (EOF guard)
- **WHEN** a curated clip has `start: 100.0`, `end: 121.0`, and `meta.duration_sec: 120.0`
- **THEN** the fetcher clamps `buffer_end_sec: 120.0` and `trim_end_sec: 120.0` so the slice never exceeds `meta.duration_sec`

### Requirement: YouTube segment-only video download via `yt-dlp --download-sections`
When `01_meta.json` specifies an external URL (`youtube_url` or `external_url`), the live clip fetcher SHALL acquire each clip's `spans` with frame-accurate cuts (via Smart Source Cache local slicing when eligible, or per-clip remote stream / `--download-sections --force-keyframes-at-cuts`), stitch multi-span clips, validate with `ffprobe`, scale workers adaptively (`3..4` local `>= 4` vCPU, `<= 2` remote/VPS), and persist `04_clips_raw.json`.

#### Scenario: Downloading shortlisted YouTube clip segments
- **WHEN** Block 4 runs on an external URL job that does not qualify for Smart Source Cache (e.g., `duration_sec <= 300s` or `<= 3` primary clips)
- **THEN** the adapter slices each clip's `spans` with frame accuracy via remote stream or `--download-sections`, stitches multi-span jump-cuts when present, validates streams and physical duration via `ffprobe`, and writes `04_clips_raw.json`

### Requirement: Selective clip fetching for Review Mode and `uploaded_media` slicing
When `ctx.job_config.selected_clip_ids` is non-empty (Review Mode), the live clip fetcher SHALL slice strictly the matching `clip_id` entries from `03_clips_plan.json` and SHALL NOT substitute unselected reserve candidates if a user-selected clip fails. When `01_meta.json` has `source_type: "uploaded_media"`, the live clip fetcher SHALL slice `[buffer_start_sec, buffer_end_sec]` via `ffmpeg` from the presigned R2 URL or resolved workspace media file into `clips_raw/<clip_id>.mp4`.

#### Scenario: Fetching only user-selected clips from Review Mode
- **WHEN** `03_clips_plan.json` contains `clip_01`, `clip_02`, and reserve `clip_03`, `ctx.job_config.selected_clip_ids` is `["clip_01", "clip_02"]`, and `clip_02` fails all recovery tiers
- **THEN** Block 4 records `clip_02` in `skipped_clips`, outputs only `clip_01` in `04_clips_raw.json`, and does NOT fetch unselected `clip_03`

#### Scenario: Slicing an `uploaded_media` clip segment via `ffmpeg`
- **WHEN** Block 4 runs on a job with `source_type: "uploaded_media"` and an uploaded video source
- **THEN** the adapter slices the frame-accurate segment via `ffmpeg` into `clips_raw/<clip_id>.mp4` and records it in `04_clips_raw.json`

### Requirement: Three-tier self-healing stream recovery and per-clip fault isolation
When `ffprobe` detects a missing or corrupted stream on `clips_raw/<clip_id>.mp4`, the clip fetcher SHALL run 3-Tier Self-Healing: Tier 1 (adaptive format fallback `bv*[height<=eff_h]+ba/bv*+ba/b` with retry on `Requested format is not available` plus `libx264`/`aac` repair), Tier 2 (`01_audio.mp3` audio muxing), and Tier 3 (isolating unrecoverable clips in `skipped_clips`).

#### Scenario: Recovering from `Requested format is not available` via Tier 1 adaptive format fallback
- **WHEN** per-clip section download encounters `Requested format is not available` under the initial selector
- **THEN** Tier 1 retries with adaptive non-progressive format selectors (`bv*[height<=eff_h]+ba/bv*+ba/b` / `bv*+ba/b`) and completes the clip slice

#### Scenario: Recovering a silent video slice via Tier 2 audio injection from `01_audio.mp3`
- **WHEN** a sliced raw clip has a valid video stream but `ffprobe` reports no audio stream, and `01_audio.mp3` is available
- **THEN** Block 4 slices the matching time spans from `01_audio.mp3`, muxes the audio into `clips_raw/<clip_id>.mp4`, and passes `ffprobe` validation

#### Scenario: Isolating a single unrecoverable clip via Tier 3 without failing the job
- **WHEN** `clip_02` fails all recovery tiers while `clip_01` succeeds
- **THEN** Block 4 records `clip_02` in `04_clips_raw.json.skipped_clips` and outputs `clip_01` in `clips` so the job completes for `clip_01`

### Requirement: Targeted single-clip re-fetching with multi-span safe trim overrides and merge-in-place
When executed with `target_clip_id` (and optional `ClipOverrides` containing `trim_start_sec` and/or `trim_end_sec`), the live clip fetcher SHALL fetch and slice only `target_clip_id`, apply `trim_start_sec` exclusively to `spans[0].start` and `trim_end_sec` exclusively to `spans[-1].end` (preserving any interior jump-cut spans), and merge the updated `RawClipItem` into the existing `04_clips_raw.json` without removing sibling clips.

#### Scenario: Re-fetching a single trimmed clip while preserving sibling raw clips
- **WHEN** `04_clips_raw.json` already contains `clip_01` and `clip_02`, and Block 4 runs with `target_clip_id="clip_02"` and `trim_start_sec` shifted earlier by 2 seconds
- **THEN** Block 4 slices only `clip_02` using the adjusted first span start and writes `04_clips_raw.json` containing the unchanged `clip_01` entry alongside the updated `clip_02` entry

### Requirement: E2B Smart Source Cache for long external videos with multiple clips
When running inside E2B Sandbox on an external URL with `300.0 < duration_sec <= 5400.0`, primary clip count `> 3`, no `target_clip_id`, and `/tmp` free space `>= 2.5 GiB`, Block 4 SHALL download the source once at adaptive height matching `output_resolution` (`720p`/`1080p`, prioritizing `avc1+m4a`) into a temporary directory outside `ctx.workspace`, slice all clips locally, delete the cache in `finally:`, and fall back to per-clip slicing if caching fails.

#### Scenario: Downloading once and slicing locally inside E2B for a 1-hour video with 6 primary clips
- **WHEN** Block 4 runs in E2B Sandbox on a `3600.0s` external URL with `target_max_clips: 6`, `output_resolution: "720p"`, and `>= 2.5 GiB` free in `/tmp`
- **THEN** Block 4 downloads the source once capped at `<= 720p` into an isolated temp directory outside `ctx.workspace`, slices all 6 clips locally via FFmpeg, and removes the temporary cache directory before returning

#### Scenario: Bypassing Smart Source Cache when primary clip count is 3 or fewer despite reserve candidates
- **WHEN** `03_clips_plan.json` has `target_max_clips: 3` and `5` total candidates (3 primary + 2 reserve) on a `1800.0s` video
- **THEN** Block 4 evaluates `primary_count == 3` (`<= 3`), skips full-video caching, and uses the per-clip slicing path

#### Scenario: Falling back cleanly to per-clip slicing when Smart Source Cache fails or disk is low
- **WHEN** Smart Source Cache fails during full download or `/tmp` free disk is below `2.5 GiB`
- **THEN** Block 4 removes any partial cache files and falls back transparently to per-clip stream/section slicing

### Requirement: Silent Reserve Pool replacement in Auto Mode
In Auto Mode (`selected_clip_ids` empty), Block 4 SHALL slice only the top `primary_limit` clips (`target_max_clips` or `job_config.max_clips`) first and SHALL fetch candidates from the Reserve Pool (`plan.clips[primary_limit:]`) one by one only when primary clips fail, stopping once `primary_limit` healthy clips are produced or reserves are exhausted.

#### Scenario: Skipping reserve candidates when all primary clips succeed
- **WHEN** Auto Mode runs on `03_clips_plan.json` with `target_max_clips: 4` and `6` candidates (`clip_01..clip_06`), and `clip_01..clip_04` all succeed
- **THEN** Block 4 writes only `clip_01..clip_04` to `04_clips_raw.json` without slicing `clip_05` or `clip_06`

#### Scenario: Replacing a failed primary clip with a reserve candidate in Auto Mode
- **WHEN** Auto Mode runs with `target_max_clips: 4` and `6` candidates (`clip_01..clip_06`), and `clip_03` fails all recovery tiers
- **THEN** Block 4 records `clip_03` in `skipped_clips`, slices reserve `clip_05`, and writes `4` healthy clips (`clip_01`, `clip_02`, `clip_04`, `clip_05`) to `04_clips_raw.json`
