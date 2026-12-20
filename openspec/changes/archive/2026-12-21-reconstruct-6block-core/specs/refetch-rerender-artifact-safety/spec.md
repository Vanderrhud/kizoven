# Spec Delta

## REMOVED Requirements

### Requirement: Stage rendered MP4, ASS, and poster outputs before switching the render manifest

**Reason**: All-or-nothing batch manifest promotion discarded earlier valid clips whenever a later clip failed in a multi-clip render.
**Migration**: Replaced by `Stage and publish each rendered clip independently to the render manifest`, which preserves per-clip atomic staging and promotes each validated clip into `06_render_manifest.json` independently.

## ADDED Requirements

### Requirement: Stage and publish each rendered clip independently to the render manifest

The renderer MUST stage `.ass` subtitles, `.mp4` video, and `.jpg` poster files for each clip inside a same-filesystem staging directory under `output/`, validate that clip's outputs, and atomically promote staged files via `os.replace` before updating `06_render_manifest.json` per clip so earlier valid renders survive if a later clip fails.

#### Scenario: Failed single-clip rerender leaves published outputs and manifest untouched

- **WHEN** published `output/clip_01.ass`, `output/clip_01.mp4`, `output/clip_01.jpg`, and `06_render_manifest.json` exist and a rerender with `target_clip_id="clip_01"` fails (FFmpeg non-zero exit or empty MP4)
- **THEN** previously published `output/clip_01.*` files and `06_render_manifest.json` remain unchanged and the staging directory is removed

#### Scenario: Multi-clip render failure on a later clip preserves earlier published clips

- **WHEN** a multi-clip render succeeds on `clip_01` and fails on `clip_02`
- **THEN** `clip_01` outputs (`output/clip_01.ass`, `output/clip_01.mp4`, and poster when generated) remain promoted and published in `06_render_manifest.json`, no staged files for `clip_02` are promoted, and the failed staging directory is cleaned up

#### Scenario: Successful rerender promotes files before switching manifest with canonical paths

- **WHEN** rendering succeeds for a clip
- **THEN** staged `.ass`, `.mp4`, and `.jpg` files are atomically moved via `os.replace` into `output/`, `06_render_manifest.json` references canonical `output/<clip_id>.*` paths (never `.tmp_*` staging paths) and preserves non-targeted clips, and the staging directory is removed

#### Scenario: Successful rerender with non-fatal poster failure clears stale poster

- **WHEN** clip MP4 rendering succeeds, poster extraction fails non-fatally (`poster_path=None`), and an older `output/<clip_id>.jpg` existed on disk
- **THEN** `.ass` and `.mp4` are promoted, stale `output/<clip_id>.jpg` is deleted so disk state matches `poster_path: null` in `06_render_manifest.json`, and the staging directory is removed

### Requirement: Renderer Audio Stream Verification Prevents Silent Mute Exports

Before deciding whether to mux audio during rendering, Block 6 MUST distinguish `ffprobe` execution, timeout, or JSON parsing failures from a verified silent media file, failing the clip render on probe errors instead of exporting a silently muted MP4.

#### Scenario: Transient ffprobe failure fails clip render instead of publishing muted video

- **WHEN** `ffprobe` returns a non-zero exit code, times out, or emits invalid JSON while inspecting `clips_raw/<clip_id>.mp4`
- **THEN** Block 6 raises an explicit audio probe error for that clip and does not publish a video-only MP4

#### Scenario: Verified silent raw clip renders cleanly without audio mapping

- **WHEN** `ffprobe` exits cleanly with valid JSON reporting zero audio streams on `clips_raw/<clip_id>.mp4`
- **THEN** Block 6 treats the clip as verified silent media and renders without failing on missing audio

### Requirement: Honest 1080p Export Guard

The system MUST prevent upscaling `720p` raw intermediates or `<1080p` sources into `1080p` exports: requests for `1080p` on sources below `1080p` height MUST be rejected cleanly, and upgrading a clip from `720p` to `1080p` when existing `clips_raw/<clip_id>.mp4` is below `1080p` MUST route through Block 4 (`clip_fetcher`) rather than rendering directly from the lower-resolution intermediate.

#### Scenario: Source below 1080p rejects 1080p export request

- **WHEN** `01_meta.json` records a source video height below `1080` pixels and a user requests `output_resolution="1080p"` for a clip override or re-render
- **THEN** the system rejects the `1080p` request with a clear validation error instead of silently upscaling

#### Scenario: Resolution upgrade from 720p raw clip routes through clip_fetcher

- **WHEN** a source supports `1080p` (`source_height >= 1080`), an existing `clips_raw/<clip_id>.mp4` was fetched at `720p`, and the owner switches the clip override to `output_resolution="1080p"`
- **THEN** re-render block selection includes `clip_fetcher` before `renderer` so the clip is fetched at `1080p` rather than upscaled from the `720p` intermediate

### Requirement: Inward-Trim Raw Clip Reuse Within Buffer Bounds

Block 4 MUST retain buffer metadata (`buffer_start_sec`, `buffer_end_sec`) reflecting the fetched raw clip window, and re-render routing MUST reuse an existing `clips_raw/<clip_id>.mp4` without refetching when an inward trim remains strictly inside `[buffer_start_sec, buffer_end_sec]` and resolution requirements are satisfied.

#### Scenario: Inward trim within buffered raw clip skips clip_fetcher

- **WHEN** an existing `clips_raw/<clip_id>.mp4` covers `[buffer_start_sec, buffer_end_sec]` at the required resolution and the owner trims `trim_start_sec`/`trim_end_sec` inward inside that window
- **THEN** `PATCH` and re-render routing skip `clip_fetcher` and reuse the existing raw clip for rendering

#### Scenario: Outward trim beyond buffered raw clip triggers clip_fetcher

- **WHEN** the owner expands `trim_start_sec` earlier than `buffer_start_sec` or `trim_end_sec` later than `buffer_end_sec`
- **THEN** re-render routing includes `clip_fetcher` so the extended source window is fetched before rendering
