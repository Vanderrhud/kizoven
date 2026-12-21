# Proposal: Media Engine Precision & Reframer Optimization

## Why

The media pipeline currently computes clip spans, word boundaries, and ASS karaoke timestamps in floating-point seconds, relies on host system fonts for `Noto Sans` and `Lato Black` (falling back to DejaVu Sans when missing, breaking WYSIWYG parity with the browser), and decodes full-resolution video via repeated random seeks in `Reframer`. Standardizing timeline arithmetic on integer `90,000 ticks/s`, pinning byte-identical OFL font binaries across worker and browser assets, switching `Reframer` to single-pass sequential low-resolution proxy decoding, and locking crop-track reuse for text/subtitle-only rerenders improves render speed, memory predictability, and preview-to-export parity.

## What Changes

- Standardize source timeline span math and ASS centisecond conversion on an integer `90,000 ticks/s` timebase (`TIMELINE_TICKS_PER_SEC = 90_000`) in `schemas.py` and `renderer.py` while keeping external JSON float fields backward-compatible.
- Pin byte-identical SIL OFL font binaries (`Lato-Black.ttf`, `NotoSans-Bold.ttf`, `NotoSans-Regular.ttf`, `OFL.txt`) plus a checksum manifest in `kizoven-api/app/assets/fonts/` and `kizoven-app/public/fonts/`, wire FFmpeg `ass=<path>:fontsdir=<dir>` in `renderer.py`, and bundle them into the E2B template build.
- Enforce even-aligned integer crop coordinates (`w`, `h`, `x`, `y`) and deterministic `fit_blur` filtergraph recipes in `renderer.py`.
- Replace repeated full-resolution random-seeking in `LiveReframerAdapter` (`reframer.py`) with a single sequential 360p FFmpeg rawvideo proxy pass storing compact sampled `(t, t + 100ms)` JPEG pairs for scene-cut detection and focal-center sampling, with automatic fallback to `cv2.VideoCapture` when FFmpeg is unavailable.
- Verify and lock crop-track reuse (`04_crop_plan.json` + `clips_raw`) so text/subtitle-only rerenders (`subtitle_preset`, `subtitle_style`, `word_edits`) route strictly to `["renderer"]` without re-running `clip_fetcher` or `reframer`.

## Capabilities

### New Capabilities
- `media-engine-precision`: Deterministic `90,000 ticks/s` timeline arithmetic, pinned identical worker/browser font binaries with FFmpeg `fontsdir`, even-aligned crop geometry, sequential low-res Reframer proxy decoding, and verified crop-track reuse for subtitle-only rerenders.

### Modified Capabilities
<!-- Existing clip-export-workflow and draft-clip-revisions requirements remain intact. -->

## Impact

- Contracts & Media Blocks: `kizoven-api/app/contracts/schemas.py`, `kizoven-api/app/blocks/renderer.py`, `kizoven-api/app/blocks/reframer.py`, `kizoven-api/app/config.py`.
- Pinned Font Assets & E2B Template: `kizoven-api/app/assets/fonts/`, `kizoven-app/public/fonts/`, `kizoven-api/app/compute/e2b_template/Dockerfile`.
- Tests: `kizoven-api/tests/test_media_precision.py`, `kizoven-api/tests/test_renderer.py`, `kizoven-api/tests/test_reframer.py`.
- Documentation: `docs/living/ARCHITECTURE.md`.
