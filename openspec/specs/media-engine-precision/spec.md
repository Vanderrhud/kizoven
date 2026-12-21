# media-engine-precision Specification

## Purpose

Standardize Kizoven's media engine on integer `90,000 ticks/s` timeline arithmetic, byte-identical pinned worker/browser subtitle font binaries, even-aligned crop geometry, single-pass sequential low-resolution Reframer proxy decoding, and verified crop-track reuse on subtitle-only rerenders.

## Requirements

### Requirement: Integer 90,000 ticks/s Timeline Math and ASS Centisecond Precision

Timeline span duration, global-to-clip interval mapping, trim clamping, and ASS subtitle centisecond formatting SHALL compute in integer `90,000 ticks/s` (`TIMELINE_TICKS_PER_SEC = 90_000`) before converting to output seconds or ASS centiseconds, preventing floating-point boundary drift across editor and renderer.

#### Scenario: Multi-span word mapping avoids floating-point drift
- **WHEN** a multi-span clip maps words near span boundaries (such as `0.1 + 0.2` or repeated `1/3` second spans) into clip-local time and ASS karaoke centiseconds
- **THEN** integer `90,000 ticks/s` conversion yields identical deterministic intervals and exact centisecond durations without drift

#### Scenario: ASS timestamp formatting converts ticks without rounding error
- **WHEN** `format_ass_timestamp` formats timestamps derived from `90,000 ticks/s` values
- **THEN** exact centisecond boundaries (`900` ticks per centisecond) format identically to `H:MM:SS.cc`

### Requirement: Pinned Identical Subtitle Font Binaries Across Worker and Browser

The repository MUST pin byte-identical SIL OFL font binaries (`Lato-Black.ttf`, `NotoSans-Bold.ttf`, `NotoSans-Regular.ttf`) and a SHA-256 manifest in both `kizoven-api/app/assets/fonts/` and `kizoven-app/public/fonts/`. The FFmpeg subtitle filtergraph MUST pass `fontsdir` pointing to the pinned fonts directory so burned subtitles use the exact pinned font binaries rather than arbitrary host fallback fonts.

#### Scenario: Worker and browser font binaries stay byte-identical
- **WHEN** the pinned font manifest and directories are verified
- **THEN** every font file listed in the manifest exists in both `kizoven-api/app/assets/fonts/` and `kizoven-app/public/fonts/` with identical SHA-256 digests

#### Scenario: Renderer FFmpeg filtergraph binds fontsdir to pinned fonts
- **WHEN** `LiveRendererAdapter` builds an FFmpeg filtergraph with an `.ass` subtitle file and the pinned fonts directory is available
- **THEN** the `ass=` filter includes the escaped `:fontsdir=<path>` option referencing the pinned fonts directory

### Requirement: Even-Aligned Crop Geometry and Deterministic Fit-Blur Filtergraph

`build_ffmpeg_filtergraph` and crop box computation MUST produce strictly even integer pixel coordinates `(w, h, x, y)` clamped within source frame bounds and use a deterministic explicit blur filter recipe for `fit_blur` layouts.

#### Scenario: Odd source offsets clamp to even integer crop boxes
- **WHEN** a crop region centers on an odd pixel coordinate inside a landscape source frame
- **THEN** `_crop_box_for_aspect` returns even integers `(crop_w, crop_h, crop_x, crop_y)` with `0 <= crop_x <= src_w - crop_w` and `0 <= crop_y <= src_h - crop_h`

### Requirement: Sequential Low-Resolution Proxy Decoding in Reframer

`LiveReframerAdapter` SHALL decode landscape clips in a single sequential low-resolution (`360p`) FFmpeg rawvideo proxy pass to compute scene cuts and cache compact `(t, t + 100ms)` frame pairs for focal-center detection, falling back cleanly to `cv2.VideoCapture` when FFmpeg is unavailable or fails.

#### Scenario: Sequential FFmpeg proxy pass plans multi-shot reframing without random seeking
- **WHEN** `LiveReframerAdapter` plans a landscape `single_smart` clip with FFmpeg available
- **THEN** it decodes the clip window once sequentially at 360p via FFmpeg pipe, detects scene cuts and focal centers from the sequential proxy pairs, and produces valid even-aligned `ClipCropPlan` shots

#### Scenario: Unavailable FFmpeg falls back gracefully to OpenCV VideoCapture
- **WHEN** the FFmpeg proxy subprocess is unavailable or exits non-zero
- **THEN** `LiveReframerAdapter` falls back to `cv2.VideoCapture` without failing the clip

### Requirement: Verified Crop-Track Reuse on Text and Subtitle-Only Rerenders

When a clip rerender changes only subtitle settings (`subtitle_preset`, `subtitle_style`, or `word_edits`) while keeping trim bounds, framing mode, and output resolution compatible with existing `clips_raw` and `04_crop_plan.json`, the orchestrator MUST route execution exclusively to `["renderer"]` and reuse the existing crop plan without re-running `clip_fetcher` or `reframer`.

#### Scenario: Subtitle style and word edit rerender skips fetch and reframe
- **WHEN** an owner edits `subtitle_preset`, `subtitle_style` (position, colors, font scale, uppercase, words per caption), or `word_edits` on a rendered clip and triggers a rerender
- **THEN** execution runs only `renderer`, reuses `04_crop_plan.json` and `clips_raw`, and publishes the updated clip
