# Tasks: Media Engine Precision & Reframer Optimization

## 1. Integer 90,000 ticks/s Timeline Math & Even Crop Geometry

- [x] 1.1 Add `TIMELINE_TICKS_PER_SEC = 90_000`, `seconds_to_ticks`, `ticks_to_seconds`, and `ticks_to_ass_centiseconds` in `kizoven-api/app/contracts/schemas.py`, and upgrade `total_spans_duration`, `map_global_to_clip_time`, `map_global_interval_to_clip_spans`, and `apply_clip_trim_overrides` to execute span math in integer ticks; verify deterministic tick-math unit tests pass.
- [x] 1.2 Update `format_ass_timestamp`, `generate_ass_subtitles`, and `_crop_box_for_aspect` in `kizoven-api/app/blocks/renderer.py` to use `90,000 ticks/s` integer centisecond locking and strictly even-aligned `(w, h, x, y)` crop boxes; verify renderer unit tests pass.

## 2. Pinned Font Binaries & FFmpeg `fontsdir` Binding

- [x] 2.1 Pin byte-identical SIL OFL font binaries (`Lato-Black.ttf`, `NotoSans-Bold.ttf`, `NotoSans-Regular.ttf`, `OFL.txt`) and `manifest.json` (with SHA-256 digests and preset mappings) in `kizoven-api/app/assets/fonts/` and `kizoven-app/public/fonts/`, and add `renderer_fonts_dir` in `kizoven-api/app/config.py`; verify font parity tests confirm exact SHA-256 match across both directories.
- [x] 2.2 Wire `:fontsdir=<escaped_path>` into `build_ffmpeg_filtergraph` and `LiveRendererAdapter` in `kizoven-api/app/blocks/renderer.py` and ensure E2B worker packaging/Dockerfile (`kizoven-api/app/compute/e2b_template/Dockerfile`) preserves the pinned fonts directory; verify filtergraph and live FFmpeg burn-in tests pass.

## 3. Sequential Low-Res Reframer Proxy & Crop-Track Reuse

- [x] 3.1 Upgrade `LiveReframerAdapter` in `kizoven-api/app/blocks/reframer.py` to decode landscape clips via a single-pass sequential 360p FFmpeg rawvideo proxy (`fps=10`, storing compact `(t, t + 100ms)` JPEG pairs for scene-cut detection and focal-center sampling) with automatic fallback to `cv2.VideoCapture`; verify Reframer sequential proxy and fallback tests pass.
- [x] 3.2 Add dedicated tests in `kizoven-api/tests/test_media_precision.py` verifying subtitle-only rerenders (`subtitle_preset`, `subtitle_style`, `word_edits`) route strictly to `["renderer"]` reusing `04_crop_plan.json` and `clips_raw`, and document the precision/font/reframer contracts in `docs/living/ARCHITECTURE.md`.

## 4. Verification

- [x] 4.1 Run `kizoven-api/tests/test_media_precision.py`, `test_renderer.py`, `test_reframer.py`, the full `kizoven-api` pytest suite against `autoclipper_test`, and `openspec validate --all --strict`, confirming zero failures.

## Workflow follow-up

- Archive the change via `openspec archive` after verification passes and commit locally on `feat/reconstruct-6block-core`.
