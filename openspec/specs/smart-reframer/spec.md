# smart-reframer Specification

## Purpose
Delivers live Block 5 (`reframer`) CPU-efficient 9:16 smart framing using `360p` scene-cut detection, downscaled face detection, speaker diarization alignment, and hysteresis/deadzone shot stabilization.

## Requirements

### Requirement: Live Block 5 adapter registration
The system SHALL register `scene_face_reframer` (`mode: "live"`) as the default active adapter for Block 5 (`reframer`) while retaining `stub_reframer` (`mode: "stub"`) in the block's available adapters list.

#### Scenario: Querying Block 5 registration metadata
- **WHEN** a client requests `GET /api/blocks`
- **THEN** Block 5 (`reframer`) reports `active_adapter: "scene_face_reframer"` and `mode: "live"`
- **AND** `available_adapters` includes both `scene_face_reframer` and `stub_reframer`

### Requirement: Scene-cut and diarization shot partitioning with minimum duration hysteresis
For each raw clip in `04_clips_raw.json`, the live reframer SHALL map speaker boundaries from `02_transcript.json` onto the clip-local timeline `0.0s..clip_dur` via `map_global_to_clip_time(t_global, item.spans)`, partition the clip into shots enforcing `reframer_min_shot_sec` (default `2.0` seconds), and split any long shot (`> 4.0` seconds) into `~2.5–3.0` second sub-intervals before deadzone merging so moving subjects are tracked smoothly.

#### Scenario: Filtering out sub-hysteresis shot boundaries
- **WHEN** candidate scene or speaker boundaries occur at `1.0s`, `1.8s`, and `3.5s` with `reframer_min_shot_sec: 2.0`
- **THEN** the reframer suppresses the `1.8s` boundary and enforces minimum shot duration hysteresis

#### Scenario: Splitting a long static shot into sub-intervals to track a walking subject
- **WHEN** a 10-second shot has no scene cuts (`0.0s..10.0s`) and the subject walks from `x=0.25` in the first half to `x=0.75` in the second half (`|0.75 - 0.25| >= 0.06`)
- **THEN** sub-interval tracking evaluates the sub-intervals and emits separate camera shots tracking the subject's movement from `0.25` to `0.75`

### Requirement: Active-speaker 9:16 framing (`single_face`, `center_crop`, `fit_blur`) on `360p` frames
For each shot interval in `single_smart` mode, the live reframer SHALL enforce 1-clip-1-framing-mode consistency, select the active speaker among `>= 2` valid faces (`width >= 5%`) by measuring YuNet Mouth ROI activity (`det[10..13]` and nose `det[8..9]` across adjacent `t` and `t + 100ms` frames) with Deepgram `active_speaker` position memory as a multi-face tie-breaker, or activate the Motion & Visual Saliency fallback tracker when zero faces are detected before falling back to `center_crop`.

#### Scenario: Selecting the active speaker for two horizontally separated faces while `split_screen` is parked
- **WHEN** a two-person shot contains a slightly larger passive face (`x=0.25`, zero mouth ROI change between `t` and `t + 100ms`) and a speaking face (`x=0.75`, high mouth ROI activity between `t` and `t + 100ms`) while `split_screen` is disabled
- **THEN** the reframer selects `layout: "single_face"` centered on the active speaker at `x=0.75`

#### Scenario: Selecting `single_face` for a single detected face
- **WHEN** a shot contains one detected face at normalized horizontal center `0.28`
- **THEN** the reframer assigns `layout: "single_face"` with one normalized `CropRegion` horizontally centered around `0.28` and clamped within `[0.0, 1.0]`

#### Scenario: Falling back to `center_crop` when zero faces are detected
- **WHEN** a shot contains zero detected faces and the Motion & Visual Saliency fallback tracker finds no single dominant horizontal focal center (or finds a dominant action center at `x_focus`)
- **THEN** the reframer centers the 9:16 region on `x_focus` when dominant or falls back cleanly to `layout: "center_crop"`

### Requirement: Deadzone shot merging to eliminate camera jitter
When two consecutive shots have the same `layout` and their primary horizontal crop `x` coordinates differ by less than `reframer_deadzone` (default `0.06`), the live reframer SHALL merge them into a single continuous shot in `04_crop_plan.json`.

#### Scenario: Merging consecutive `single_face` shots within deadzone
- **WHEN** shot 1 (`10.0s..14.0s`) and shot 2 (`14.0s..18.0s`) both have `layout: "single_face"` with crop `x` values `0.30` and `0.33` (`|0.30 - 0.33| < 0.06`)
- **THEN** the reframer merges them into one shot spanning `10.0s..18.0s` in `04_crop_plan.json`

### Requirement: Minimum face size filtering, temporal majority voting, and vertical source bypass
When analyzing sample frames in `single_smart` mode, the live reframer SHALL ignore detected faces whose bounding-box width is less than `5%` of the frame width, select the dominant face using temporal majority voting across sample frames rather than picking the frame with the highest raw face count, and automatically bypass horizontal 16:9 cropping when the source video is already vertical or square (`source_width <= source_height`) or when `ctx.job_config.framing_mode` is `"fit_blur"`.

#### Scenario: Ignoring small background faces and tracking the dominant subject without `split_screen`
- **WHEN** a shot contains a primary singer/speaker face (`width >= 0.05`) and a small background face (`width < 0.05`) or secondary person
- **THEN** the reframer ignores the small background face, never emits `split_screen`, and emits `layout: "single_face"` centered on the dominant face

#### Scenario: Emitting `fit_blur` layout when `framing_mode` is `fit_blur`
- **WHEN** Block 5 runs on a job with `ctx.job_config.framing_mode == "fit_blur"`
- **THEN** the reframer emits a single continuous shot per clip with `layout: "fit_blur"` and a full-frame `CropRegion(x=0.0, y=0.0, width=1.0, height=1.0)`

### Requirement: Targeted single-clip reframing with per-clip framing override and merge-in-place
When executed with `target_clip_id` (and optional `ClipOverrides` specifying `framing_mode`), the live reframer SHALL reframe only `target_clip_id` using the overridden `framing_mode` (`single_smart` or `fit_blur`) and merge the updated `ClipCropPlan` into the existing `04_crop_plan.json` without removing or modifying sibling clips.

#### Scenario: Switching framing mode on one clip without recomputing sibling clips
- **WHEN** `04_crop_plan.json` already contains `clip_01` (`single_face`) and `clip_02` (`single_face`), and Block 5 runs with `target_clip_id="clip_02"` and `ClipOverrides(framing_mode="fit_blur")`
- **THEN** Block 5 recomputes only `clip_02` as `fit_blur` and writes `04_crop_plan.json` preserving `clip_01` untouched
