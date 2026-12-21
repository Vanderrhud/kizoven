# Design: Media Engine Precision & Reframer Optimization

## Context

See `proposal.md` for motivation. Currently `schemas.py` and `renderer.py` do span and subtitle timing in Python floats, `renderer.py` passes `ass=<rel>` without `fontsdir` (causing `libass` to fall back to DejaVu Sans when `Lato Black` / `Noto Sans` are missing on the host), `_crop_box_for_aspect` only guarantees even `w`/`h` (not even `x`/`y`), and `reframer.py` uses repeated random `cv2.VideoCapture.set(CAP_PROP_POS_MSEC, ...)` seeks on full-resolution video.

## Goals / Non-Goals

**Goals:**
- Exact integer `90,000 ticks/s` timeline arithmetic for spans, trim bounds, word mapping, and ASS centiseconds while preserving float JSON schemas.
- Byte-identical OFL fonts (`Lato-Black.ttf`, `NotoSans-Bold.ttf`, `NotoSans-Regular.ttf`) pinned in both `kizoven-api/app/assets/fonts/` and `kizoven-app/public/fonts/`, loaded explicitly via FFmpeg `ass=<path>:fontsdir=<dir>`.
- Single-pass sequential 360p FFmpeg proxy decode in `LiveReframerAdapter` with bounded memory and clean `cv2.VideoCapture` fallback.
- Strictly even `(w, h, x, y)` crop boxes and locked crop-track reuse tests for subtitle-only rerenders (`subtitle_preset`, `subtitle_style`, `word_edits`).

**Non-Goals:**
- Changing browser UI components or adding CSS `@font-face` rules in `kizoven-app` pages (only placing byte-identical pinned binaries under `kizoven-app/public/fonts/` so the UI overhaul consumes them directly).
- Replacing OpenCV YuNet face detection or changing `ClipCropPlan` JSON schema incompatibly.

## Decisions

1. **Integer `90,000 ticks/s` Timebase (`schemas.py`, `renderer.py`)**
   - `TIMELINE_TICKS_PER_SEC = 90_000` (divisible cleanly by `100` for ASS centiseconds -> `900` ticks/cs, by `1000` for ms -> `90` ticks/ms, and by standard video frame rates `24, 25, 30, 50, 60`).
   - Helpers: `seconds_to_ticks(sec)`, `ticks_to_seconds(ticks)`, `ticks_to_ass_centiseconds(ticks)`.
   - `total_spans_duration`, `map_global_to_clip_time`, `map_global_interval_to_clip_spans`, `apply_clip_trim_overrides`, `format_ass_timestamp`, and `generate_ass_subtitles` perform span summation, clamping, intersection, and centisecond locking in integer ticks.

2. **Pinned Font Binaries & `fontsdir` Escaping (`renderer.py`, `config.py`, `e2b_template/Dockerfile`)**
   - Directory layout:
     - `kizoven-api/app/assets/fonts/{Lato-Black.ttf,NotoSans-Bold.ttf,NotoSans-Regular.ttf,OFL.txt,manifest.json}`
     - `kizoven-app/public/fonts/{Lato-Black.ttf,NotoSans-Bold.ttf,NotoSans-Regular.ttf,OFL.txt,manifest.json}`
   - `Settings.renderer_fonts_dir: str = ""` (when empty, resolves to `Path(__file__).resolve().parents[1] / "assets" / "fonts"` if present).
   - Escape FFmpeg filter option value (`\`, `:`, `'`) before appending `:fontsdir=<escaped>` to `ass=<escaped_ass>` in `build_ffmpeg_filtergraph`.
   - Copy pinned fonts into `/usr/local/share/fonts/kizoven` or `/opt/autoclipper/fonts` inside `e2b_template/Dockerfile` (or note repo-bundled `app/assets/fonts` mounted/uploaded with worker code).

3. **Single-Pass Sequential 360p FFmpeg Proxy in `LiveReframerAdapter` (`reframer.py`)**
   - Probe source dimensions (`src_w`, `src_h`) via `ffprobe` (or OpenCV fallback), compute even `proxy_h = min(360, _even(src_h))` and `proxy_w = _even(max(2, int(round(src_w * proxy_h / max(1, src_h)))))`.
   - Spawn one sequential FFmpeg command:
     `ffmpeg -v error -ss <ss_offset:.3f> -t <clip_dur:.3f> -i <video_path> -an -sn -dn -vf fps=10,scale=<proxy_w>:<proxy_h>:flags=area -f rawvideo -pix_fmt bgr24 pipe:1`
   - Read exact `proxy_w * proxy_h * 3` bytes per frame (`idx = 0, 1, ...`, `t_local = idx * 0.1`):
     - When `idx % 5 == 0`: compute HSV histogram for scene-cut detection AND store JPEG-encoded bytes (`cv2.imencode(".jpg", frame, [IMWRITE_JPEG_QUALITY, 85])`) at key `idx`.
     - When `idx % 5 == 1`: store JPEG-encoded bytes at key `idx` (exact `+100ms` companion frame).
     - Immediately drop intermediate frames (`idx % 5 in (2, 3, 4)`), keeping memory ~4 MB per minute of clip.
   - `_sample_shot_focal_center` looks up the nearest `0.5s` anchor pair `(k, k + 1)` within each shot from the cached JPEG pairs (zero random seeks!).
   - If `ffmpeg` fails, times out, returns zero frames, or is unavailable (e.g., stubbed tests), automatically fall back to the existing `cv2.VideoCapture` path cleanly.

4. **Even-Aligned Crop Coordinates & Crop-Track Reuse (`renderer.py`, `runner.py`)**
   - `_crop_box_for_aspect` aligns `crop_x` and `crop_y` to even integers (`(val // 2) * 2`, clamped inside `[0, src - crop]`) alongside even `crop_w` and `crop_h`.
   - Add explicit regression tests proving `JobRunner` routes `subtitle_preset`, `subtitle_style`, and `word_edits` rerenders strictly to `["renderer"]` reusing `04_crop_plan.json` and `clips_raw`.

## Risks / Trade-offs

- **0.5s anchor snapping for focal sampling**: Snapping sample points `(25%, 50%, 75%)` to the nearest `0.5s` sequential proxy anchor (`(k, k + 1)` with exact 100ms spacing) shifts sample time by at most `±0.25s`, while preserving exact 100ms mouth-activity delta and eliminating expensive H.264 random GOP seeks.
- **Repository binary footprint**: Three OFL `.ttf` files total ~1.1 MB across both directories; keeping static hinted TTFs avoids variable-font quirks in older `libass` builds.
