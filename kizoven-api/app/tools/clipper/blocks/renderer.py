"""Live Block 6 (`renderer`) adapter: Clip-Local `.ass` (`map_global_to_clip_time`), Space-Anchored `{\\k<gap_cs>} `, Line Breakers, & `-af loudnorm -ar 44100`."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from app.tools.clipper.blocks.base import BlockAdapter, BlockContext
from app.tools.clipper.blocks.transcriber import interpolate_words
from app.platform.config import Settings, get_settings
from app.tools.clipper.contracts.schemas import (
    ClipCropPlan,
    ClipSpan,
    CropPlanArtifact,
    CropRegion,
    RawClipItem,
    RawClipsArtifact,
    RenderManifestArtifact,
    RenderedClipItem,
    SubtitlePreset,
    SubtitleStyleOverrides,
    TranscriptArtifact,
    WordEdit,
    WordTimestamp,
    map_global_interval_to_clip_spans,
    seconds_to_ticks,
    ticks_to_ass_centiseconds,
    total_spans_duration,
)

CommandRunner = Callable[..., subprocess.CompletedProcess[str]]
logger = logging.getLogger(__name__)

SILENCE_GAP_BREAKER_SEC = 0.7  # Break subtitle line immediately when silence gap > 0.7s
MAX_CHARS_PER_LINE = 24  # Multi-language character cap for crisp single-line captions
CLAUSE_END_CHARS = (",", ";", ":", "—")
SENTENCE_END_CHARS = (".", "!", "?")
_NOISE_TOKEN_RE = re.compile(
    r"(\[[^\]]*\]|\((?:music|applause|laughter|cheering|audience[^)]*|singing[^)]*|noise[^)]*)\)|[♪♫♬]+)",
    re.IGNORECASE,
)


def format_ass_timestamp(sec: float) -> str:
    """Format seconds as ASS timestamp `H:MM:SS.cc`."""
    return _format_ass_centiseconds(ticks_to_ass_centiseconds(seconds_to_ticks(sec)))


def _format_ass_centiseconds(total_cs: int) -> str:
    cs = total_cs % 100
    total_sec = total_cs // 100
    s = total_sec % 60
    total_min = total_sec // 60
    m = total_min % 60
    h = total_min // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def sanitize_subtitle_word(text: str) -> str:
    """Strip non-speech noise tags (`[AUDIENCE CHEERING]`, `[MUSIC]`, `(Laughter)`, `♪`, `♫`, `♬`)."""
    cleaned = _NOISE_TOKEN_RE.sub("", text or "")
    cleaned = "".join(ch for ch in cleaned if ch >= " " or ch == "\t")
    return (
        cleaned.replace("\\", "\\\\")
        .replace("{", "(")
        .replace("}", ")")
        .replace("\n", " ")
        .strip()
    )


def _build_ass_style_line(
    preset: SubtitlePreset,
    *,
    font_size: int,
    outline_px: int,
    margin_v: int,
    subtitle_style: SubtitleStyleOverrides | None = None,
) -> str:
    """Build the `[V4+ Styles]` definition for one of the 4 subtitle presets."""
    def ass_color(value: str | None, default: str) -> str:
        if value is None:
            return default
        return f"&H00{value[5:7]}{value[3:5]}{value[1:3]}".upper()

    highlight = subtitle_style.highlight_color if subtitle_style else None
    text_color = ass_color(subtitle_style.text_color if subtitle_style else None, "&H00FFFFFF")
    if preset == "clean_karaoke":
        return (
            f"Style: Karaoke,Noto Sans,{font_size},{ass_color(highlight, '&H00A0FF00')},{text_color},"
            f"&H00000000,&H60000000,-1,0,0,0,100,100,0,0,1,{outline_px},1,2,40,40,{margin_v},1"
        )
    if preset == "boxed_highlight":
        return (
            f"Style: Karaoke,Lato Black,{font_size},{ass_color(highlight, '&H0000E5FF')},{text_color},"
            f"&HAA000000,&HAA000000,-1,0,0,0,100,100,0,0,3,{outline_px + 2},0,2,40,40,{margin_v},1"
        )
    # Default: viral_pop
    return (
        f"Style: Karaoke,Lato Black,{font_size},{ass_color(highlight, '&H0000D7FF')},{text_color},"
        f"&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{outline_px + 1},2,2,40,40,{margin_v},1"
    )


def _match_word_edit(
    w_start: float,
    w_end: float,
    edits: list[WordEdit] | None,
) -> str | None:
    """Match a transcript word against timestamp-anchored `WordEdit` overrides (`<= 5ms` tolerance)."""
    if not edits:
        return None
    s_ms = int(round(w_start * 1000.0))
    e_ms = int(round(w_end * 1000.0))
    for we in edits:
        if we.start_ms == s_ms and we.end_ms == e_ms:
            return we.text
    for we in edits:
        if abs(we.start_ms - s_ms) <= 5 and abs(we.end_ms - e_ms) <= 5:
            return we.text
    return None


def generate_ass_subtitles(
    transcript: TranscriptArtifact,
    *,
    trim_start_sec: float,
    trim_end_sec: float,
    spans: list[ClipSpan] | None = None,
    layout: str | None = None,
    play_res_x: int = 720,
    play_res_y: int = 1280,
    words_per_caption: int = 4,
    max_chars_per_line: int = MAX_CHARS_PER_LINE,
    subtitle_preset: SubtitlePreset = "viral_pop",
    silence_gap_sec: float = SILENCE_GAP_BREAKER_SEC,
    word_edits: list[WordEdit] | None = None,
    subtitle_style: SubtitleStyleOverrides | None = None,
) -> str:
    """Generate clip-local `.ass` subtitles via `map_global_to_clip_time`, space-anchored `{\\k}`, & smart line breakers."""
    eff_spans = spans or [
        ClipSpan(start=trim_start_sec, end=trim_end_sec, segment_ids=["S001"])
    ]
    clip_dur = max(0.5, total_spans_duration(eff_spans))
    clip_ticks = seconds_to_ticks(clip_dur)
    words: list[WordTimestamp] = []

    if subtitle_preset != "none":
        for seg in transcript.segments:
            if not seg.words and not sanitize_subtitle_word(seg.text):
                continue
            seg_words = seg.words or interpolate_words(
                seg.text, seg.start, seg.end, speaker=seg.speaker
            )
            # Filter out bracketed multi-word noise phrases like "[AUDIENCE" ... "CHEERING]"
            in_bracket_noise = False
            for w in seg_words:
                raw_tok = (w.word or "").strip()
                if raw_tok.startswith("[") and not raw_tok.endswith("]"):
                    in_bracket_noise = True
                    continue
                if in_bracket_noise:
                    if "]" in raw_tok:
                        in_bracket_noise = False
                    continue

                edited = _match_word_edit(w.start, w.end, word_edits)
                if edited is not None:
                    if not edited.strip():
                        continue
                    clean_tok = sanitize_subtitle_word(edited)
                else:
                    clean_tok = sanitize_subtitle_word(raw_tok)
                if not clean_tok:
                    continue

                mapped = map_global_interval_to_clip_spans(
                    w.start,
                    w.end,
                    eff_spans,
                    clip_dur=clip_dur,
                    allow_point=True,
                    coalesce_contiguous=True,
                )
                if not mapped:
                    continue
                s, e = max(
                    mapped, key=lambda iv: seconds_to_ticks(iv[1]) - seconds_to_ticks(iv[0])
                )
                words.append(
                    WordTimestamp(
                        word=clean_tok.upper() if subtitle_style and subtitle_style.uppercase else clean_tok,
                        start=s,
                        end=e,
                        speaker=w.speaker or seg.speaker,
                    )
                )

    font_size = max(36, int(round(play_res_y * 0.046)))
    # Adaptive margin_v: ~24% of play_res_y in fit_blur so captions sit cleanly in the lower blurred zone
    margin_v = (
        max(180, int(round(play_res_y * 0.24)))
        if layout == "fit_blur"
        else max(120, int(round(play_res_y * 0.14)))
    )
    if subtitle_style is not None:
        if subtitle_style.font_size_scale is not None:
            font_size = round(font_size * subtitle_style.font_size_scale)
        if subtitle_style.vertical_position_pct is not None:
            margin_v = round(play_res_y * subtitle_style.vertical_position_pct / 100)
        if subtitle_style.words_per_caption is not None:
            words_per_caption = subtitle_style.words_per_caption
    outline_px = max(3, int(round(play_res_y / 320.0)))
    style_line = _build_ass_style_line(
        subtitle_preset,
        font_size=font_size,
        outline_px=outline_px,
        margin_v=margin_v,
        subtitle_style=subtitle_style,
    )

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {play_res_x}\n"
        f"PlayResY: {play_res_y}\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"{style_line}\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    words.sort(key=lambda w: (w.start, w.end))

    chunks: list[list[WordTimestamp]] = []
    cur: list[WordTimestamp] = []
    cap_size = max(1, words_per_caption)
    silence_gap_ticks = seconds_to_ticks(silence_gap_sec)

    for w in words:
        if cur:
            gap = seconds_to_ticks(w.start) - seconds_to_ticks(cur[-1].end)
            speaker_changed = bool(
                w.speaker and cur[-1].speaker and w.speaker != cur[-1].speaker
            )
            projected_chars = sum(len(cw.word) for cw in cur) + len(cur) + len(w.word)
            if gap > silence_gap_ticks or speaker_changed or projected_chars > max_chars_per_line:
                chunks.append(cur)
                cur = []

        cur.append(w)
        ends_sentence = w.word.endswith(SENTENCE_END_CHARS)
        ends_clause = w.word.endswith(CLAUSE_END_CHARS) and len(cur) >= 2
        if len(cur) >= cap_size or ends_sentence or ends_clause:
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)

    events: list[str] = []
    tail_ticks = seconds_to_ticks(0.15)
    for chunk in chunks:
        line_start = seconds_to_ticks(chunk[0].start)
        raw_last_end = seconds_to_ticks(chunk[-1].end)
        line_end = min(clip_ticks, max(line_start, raw_last_end) + tail_ticks)

        # Cumulative centisecond locking from `line_start` + space-anchored `{\k<gap_cs>} `
        pieces: list[str] = []
        cursor_cs = 0
        for idx, w in enumerate(chunk):
            w_start_cs = ticks_to_ass_centiseconds(seconds_to_ticks(w.start) - line_start)
            w_end_cs = ticks_to_ass_centiseconds(seconds_to_ticks(w.end) - line_start)
            w_start_cs = max(cursor_cs, w_start_cs)
            w_end_cs = max(w_start_cs + 5, w_end_cs)
            word_cs = w_end_cs - w_start_cs

            if idx > 0:
                gap_cs = w_start_cs - cursor_cs
                if gap_cs > 0:
                    pieces.append(f"{{\\k{gap_cs}}} ")
                else:
                    pieces.append(" ")
            pieces.append(f"{{\\kf{word_cs}}}{w.word}")
            cursor_cs = w_end_cs

        if not pieces:
            continue
        dialogue = "".join(pieces)
        events.append(
            f"Dialogue: 0,{_format_ass_centiseconds(ticks_to_ass_centiseconds(line_start))},"
            f"{_format_ass_centiseconds(ticks_to_ass_centiseconds(line_end))},Karaoke,,0,0,0,,{dialogue}"
        )

    return header + "\n".join(events) + ("\n" if events else "")


def has_ass_dialogue_events(ass_text: str) -> bool:
    """Return True if an `.ass` document contains at least one `Dialogue:` event."""
    return "\nDialogue: " in ass_text


def _even(val: int, minimum: int = 2) -> int:
    aligned = (int(val) // 2) * 2
    return max(minimum, aligned)


def _crop_box_for_aspect(
    region: CropRegion,
    *,
    src_w: int,
    src_h: int,
    target_aspect: float,
) -> tuple[int, int, int, int]:
    """Compute even-aligned pixel `(w, h, x, y)` inside `(src_w, src_h)` matching target_aspect."""
    center_x = (region.x + region.width / 2.0) * src_w
    center_y = (region.y + region.height / 2.0) * src_h

    src_aspect = src_w / max(1.0, float(src_h))
    if src_aspect >= target_aspect:
        crop_h = _even(src_h)
        crop_w = _even(min(src_w, int(round(crop_h * target_aspect))))
    else:
        crop_w = _even(src_w)
        crop_h = _even(min(src_h, int(round(crop_w / target_aspect))))

    crop_x = int(round(center_x - crop_w / 2.0))
    crop_y = int(round(center_y - crop_h / 2.0))
    crop_x = _even(max(0, min(src_w - crop_w, crop_x)), minimum=0)
    crop_y = _even(max(0, min(src_h - crop_h, crop_y)), minimum=0)
    return crop_w, crop_h, crop_x, crop_y


def resolve_pinned_fonts_dir(configured: str = "") -> Path | None:
    """Find the bundled subtitle fonts, the E2B template fonts, or the configured directory."""
    if configured:
        candidates = (Path(configured).expanduser(),)
    else:
        candidates = (
            Path(__file__).resolve().parents[3] / "assets" / "fonts",
            Path("/opt/autoclipper/fonts"),
        )
    for path in candidates:
        if path.is_dir() and any(font.is_file() for font in path.glob("*.ttf")):
            return path.resolve()
    return None


def _escape_ffmpeg_filter_value(value: Path | str) -> str:
    # FFmpeg parses filtergraph separators before parsing individual option values.
    option = re.sub(r"([\\:'])", r"\\\1", str(value))
    return re.sub(r"([\\'\[\],;])", r"\\\1", option)


def build_ffmpeg_filtergraph(
    plan: ClipCropPlan,
    *,
    out_w: int,
    out_h: int,
    ass_rel_path: str | None = None,
    trim_start_sec: float | None = None,
    trim_end_sec: float | None = None,
    clip_dur_sec: float | None = None,
    fonts_dir: Path | str | None = None,
) -> tuple[str, bool]:
    """Build single-shot, True Multi-Shot (`trim`+`crop`+`concat`), or `fit_blur` FFmpeg filtergraph."""
    src_w = max(2, plan.source_width)
    src_h = max(2, plan.source_height)
    ass_suffix = f",ass={_escape_ffmpeg_filter_value(ass_rel_path)}" if ass_rel_path else ""
    if ass_rel_path and fonts_dir is not None:
        ass_suffix += f":fontsdir={_escape_ffmpeg_filter_value(fonts_dir)}"
    target_aspect = float(out_w) / float(out_h)

    first_shot = plan.shots[0]

    if first_shot.layout == "fit_blur":
        fg = (
            f"[0:v]split=2[bg][fg];"
            f"[bg]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{out_h},boxblur=20:5[bgblur];"
            f"[fg]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease[fgscaled];"
            f"[bgblur][fgscaled]overlay=(W-w)/2:(H-h)/2,setsar=1{ass_suffix}[vout]"
        )
        return fg, True

    if first_shot.layout == "split_screen" and len(first_shot.regions) >= 2:
        half_h = _even(out_h // 2)
        panel_aspect = float(out_w) / float(half_h)
        w0, h0, x0, y0 = _crop_box_for_aspect(
            first_shot.regions[0],
            src_w=src_w,
            src_h=src_h,
            target_aspect=panel_aspect,
        )
        w1, h1, x1, y1 = _crop_box_for_aspect(
            first_shot.regions[1],
            src_w=src_w,
            src_h=src_h,
            target_aspect=panel_aspect,
        )
        fg = (
            f"[0:v]split=2[vtop][vbot];"
            f"[vtop]crop={w0}:{h0}:{x0}:{y0},scale={out_w}:{half_h}:flags=lanczos,setsar=1[top];"
            f"[vbot]crop={w1}:{h1}:{x1}:{y1},scale={out_w}:{half_h}:flags=lanczos,setsar=1[bot];"
            f"[top][bot]vstack=inputs=2{ass_suffix}[vout]"
        )
        return fg, True

    if len(plan.shots) > 1:
        # Support both clip-local (0.0..clip_dur) and legacy global-offset CropShots cleanly
        shots_are_local = plan.shots[0].start < 0.5 and (
            trim_start_sec is None or trim_start_sec >= 0.5
        )
        base_start = (
            0.0
            if shots_are_local
            else (
                trim_start_sec
                if trim_start_sec is not None
                else plan.shots[0].start
            )
        )
        if clip_dur_sec is not None:
            clip_dur = max(0.5, clip_dur_sec)
        elif shots_are_local:
            clip_dur = max(0.5, plan.shots[-1].end)
        else:
            base_end = (
                trim_end_sec
                if trim_end_sec is not None
                else plan.shots[-1].end
            )
            clip_dur = max(0.5, base_end - base_start)

        k = len(plan.shots)
        split_outputs = "".join(f"[v{i}]" for i in range(k))
        chains: list[str] = [f"[0:v]split={k}{split_outputs}"]
        concat_inputs: list[str] = []

        for i, shot in enumerate(plan.shots):
            rel_s = max(0.0, round(shot.start - base_start, 3))
            rel_e = min(clip_dur, max(rel_s + 0.1, round(shot.end - base_start, 3)))
            if i == k - 1:
                rel_e = clip_dur
            cw, ch, cx, cy = _crop_box_for_aspect(
                shot.regions[0],
                src_w=src_w,
                src_h=src_h,
                target_aspect=target_aspect,
            )
            chains.append(
                f"[v{i}]trim=start={rel_s:.3f}:end={rel_e:.3f},setpts=PTS-STARTPTS,"
                f"crop={cw}:{ch}:{cx}:{cy},scale={out_w}:{out_h}:flags=lanczos,setsar=1[s{i}]"
            )
            concat_inputs.append(f"[s{i}]")

        chains.append(
            f"{''.join(concat_inputs)}concat=n={k}:v=1:a=0{ass_suffix}[vout]"
        )
        return ";".join(chains), True

    cw, ch, cx, cy = _crop_box_for_aspect(
        first_shot.regions[0],
        src_w=src_w,
        src_h=src_h,
        target_aspect=target_aspect,
    )
    vf = f"crop={cw}:{ch}:{cx}:{cy},scale={out_w}:{out_h}:flags=lanczos,setsar=1{ass_suffix}"
    return vf, False


class LiveRendererAdapter(BlockAdapter):
    """Live Block 6 adapter: clip-local `.ass` karaoke subtitles, adaptive `fit_blur` `margin_v`, & `-af loudnorm -ar 44100`."""

    block_name = "renderer"
    adapter_name = "ffmpeg_ass_renderer"
    description = (
        "Live renderer: map_global_to_clip_time .ass subtitles (noise stripping, space-anchored {\\k}, "
        "24-char/clause/speaker line breaks), adaptive fit_blur margin_v, and -af loudnorm -ar 44100"
    )
    mode = "live"
    required_artifacts = ("02_transcript.json", "04_clips_raw.json", "04_crop_plan.json")
    output_artifact = "06_render_manifest.json"

    def __init__(
        self,
        *,
        settings_provider: Callable[[], Settings] = get_settings,
        ffmpeg_bin: str = "ffmpeg",
        ffprobe_bin: str = "ffprobe",
        cmd_runner: CommandRunner = subprocess.run,
    ) -> None:
        self.settings_provider = settings_provider
        self.ffmpeg_bin = ffmpeg_bin
        self.ffprobe_bin = ffprobe_bin
        self.cmd_runner = cmd_runner

    def _has_audio_stream(self, raw_mp4: Path) -> bool:
        if not raw_mp4.is_file():
            raise FileNotFoundError(
                f"Media file not found for audio stream check: {raw_mp4}"
            )
        proc = self.cmd_runner(
            [
                self.ffprobe_bin,
                "-v",
                "error",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=codec_type",
                "-of",
                "json",
                str(raw_mp4),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            snippet = detail[-300:] if len(detail) > 300 else detail
            raise RuntimeError(
                f"ffprobe audio stream check failed for '{raw_mp4.name}' "
                f"(exit {proc.returncode}): {snippet}"
            )
        try:
            data = json.loads(proc.stdout)
        except Exception as exc:
            raise RuntimeError(
                f"ffprobe returned invalid JSON during audio stream check for '{raw_mp4.name}': {exc}"
            ) from exc
        if not isinstance(data, dict) or not isinstance(data.get("streams"), list):
            raise RuntimeError(
                f"ffprobe returned malformed streams payload for '{raw_mp4.name}'"
            )
        return len(data["streams"]) > 0

    @staticmethod
    def _merge_manifest_outputs(
        existing_manifest: RenderManifestArtifact | None,
        published_outputs: list[RenderedClipItem],
    ) -> list[RenderedClipItem]:
        if existing_manifest is None:
            return list(published_outputs)
        updated_by_id = {o.clip_id: o for o in published_outputs}
        merged_outputs = [
            updated_by_id.get(o.clip_id, o) for o in existing_manifest.outputs
        ]
        seen_ids = {o.clip_id for o in merged_outputs}
        merged_outputs.extend(o for o in published_outputs if o.clip_id not in seen_ids)
        return merged_outputs

    def run(self, ctx: BlockContext) -> RenderManifestArtifact:
        existing_manifest = (
            ctx.workspace.read_json_artifact(self.output_artifact, RenderManifestArtifact)
            if ctx.target_clip_id and ctx.workspace.has_artifact(self.output_artifact)
            else None
        )
        cfg = self.settings_provider()
        transcript = ctx.workspace.read_json_artifact(
            "02_transcript.json", TranscriptArtifact
        )
        raw_clips = ctx.workspace.read_json_artifact(
            "04_clips_raw.json", RawClipsArtifact
        )
        crop_plans = ctx.workspace.read_json_artifact(
            "04_crop_plan.json", CropPlanArtifact
        )
        plans_by_id = {p.clip_id: p for p in crop_plans.plans}
        ctx.workspace.output_dir.mkdir(parents=True, exist_ok=True)

        target_raw = (
            [item for item in raw_clips.clips if item.clip_id == ctx.target_clip_id]
            if ctx.target_clip_id
            else list(raw_clips.clips)
        )
        if ctx.target_clip_id and not target_raw:
            raise RuntimeError(
                f"Target clip_id '{ctx.target_clip_id}' not found in 04_clips_raw.json"
            )

        render_targets = [
            (item, plans_by_id[item.clip_id])
            for item in target_raw
            if item.clip_id in plans_by_id
        ]
        if not render_targets:
            raise RuntimeError(
                "No matching clips found between 04_clips_raw.json and 04_crop_plan.json"
            )

        published_outputs: list[RenderedClipItem] = []
        failures: list[tuple[str, Exception]] = []
        latest_manifest: RenderManifestArtifact | None = None

        for item, plan in render_targets:
            try:
                with tempfile.TemporaryDirectory(
                    dir=ctx.workspace.output_dir,
                    prefix=f".tmp_render_{item.clip_id}_",
                ) as stage_dir_str:
                    stage_dir = Path(stage_dir_str)
                    stage_rel_dir = stage_dir.relative_to(ctx.workspace.job_dir).as_posix()
                    output = self._render_single_clip(
                        ctx, item, plan, transcript, cfg, stage_rel_dir
                    )

                    clip_id = output.clip_id
                    for rel_path in (output.subtitle_path, output.output_path):
                        os.replace(
                            stage_dir / Path(rel_path).relative_to("output"),
                            ctx.workspace.resolve_artifact_path(rel_path),
                        )
                    target_poster = ctx.workspace.resolve_artifact_path(f"output/{clip_id}.jpg")
                    if output.poster_path is None:
                        target_poster.unlink(missing_ok=True)
                    else:
                        os.replace(stage_dir / f"{clip_id}.jpg", target_poster)

                published_outputs.append(output)
                merged_outputs = self._merge_manifest_outputs(
                    existing_manifest, published_outputs
                )
                latest_manifest = RenderManifestArtifact(
                    renderer_adapter=self.adapter_name,
                    outputs=merged_outputs,
                )
                ctx.workspace.write_json_artifact(self.output_artifact, latest_manifest)
            except Exception as exc:
                failures.append((item.clip_id, exc))

        if failures:
            if not published_outputs:
                if len(failures) == 1:
                    raise failures[0][1]
                if all(isinstance(exc, ValueError) for _, exc in failures):
                    detail = "; ".join(f"{cid}: {exc}" for cid, exc in failures)
                    raise ValueError(detail)
            detail = "; ".join(f"{cid}: {exc}" for cid, exc in failures)
            raise RuntimeError(f"Failed to render clip(s): {detail}")

        assert latest_manifest is not None
        return latest_manifest

    def _render_single_clip(
        self,
        ctx: BlockContext,
        item: RawClipItem,
        plan: ClipCropPlan,
        transcript: TranscriptArtifact,
        cfg: Settings,
        stage_rel_dir: str,
    ) -> RenderedClipItem:
        out_w = _even(cfg.renderer_output_width)
        out_h = _even(cfg.renderer_output_height)
        eff_res = (
            ctx.clip_overrides.output_resolution
            if (ctx.target_clip_id == item.clip_id and ctx.clip_overrides and ctx.clip_overrides.output_resolution is not None)
            else ctx.job_config.output_resolution
        )
        if eff_res == "1080p" and item.video_height is not None and item.video_height < 1080:
            raise ValueError(
                f"Cannot render honest 1080p from a lower-resolution raw clip "
                f"({item.clip_id}: video_height={item.video_height})"
            )
        if eff_res == "1080p" and out_w == 720 and out_h == 1280:
            out_w, out_h = 1080, 1920

        ass_rel = f"{stage_rel_dir}/{item.clip_id}.ass"
        mp4_rel = f"{stage_rel_dir}/{item.clip_id}.mp4"
        ass_abs = ctx.workspace.resolve_artifact_path(ass_rel)
        mp4_abs = ctx.workspace.resolve_artifact_path(mp4_rel)
        raw_abs = ctx.workspace.resolve_artifact_path(item.raw_path)

        spans = item.spans or [
            ClipSpan(
                start=item.trim_start_sec,
                end=item.trim_end_sec,
                segment_ids=["S001"],
            )
        ]
        layout = plan.shots[0].layout if plan.shots else None
        subtitle_preset: SubtitlePreset = (
            ctx.clip_overrides.subtitle_preset
            if (ctx.target_clip_id == item.clip_id and ctx.clip_overrides and ctx.clip_overrides.subtitle_preset is not None)
            else ctx.job_config.subtitle_preset
        )
        word_edits = (
            ctx.clip_overrides.word_edits
            if (ctx.target_clip_id == item.clip_id and ctx.clip_overrides is not None)
            else None
        )
        ass_text = generate_ass_subtitles(
            transcript,
            trim_start_sec=item.trim_start_sec,
            trim_end_sec=item.trim_end_sec,
            spans=spans,
            layout=layout,
            play_res_x=out_w,
            play_res_y=out_h,
            words_per_caption=cfg.renderer_words_per_caption,
            subtitle_preset=subtitle_preset,
            word_edits=word_edits,
            subtitle_style=(
                ctx.clip_overrides.subtitle_style
                if ctx.target_clip_id == item.clip_id and ctx.clip_overrides is not None
                else None
            ),
        )
        ass_abs.write_text(ass_text, encoding="utf-8")

        effective_ass_rel = (
            ass_rel
            if (subtitle_preset != "none" and has_ass_dialogue_events(ass_text))
            else None
        )

        # Frame-accurate Block 4 slices start at exact 0.000s (ss_offset == 0.0)
        ss_offset = max(0.0, round(item.trim_start_sec - item.buffer_start_sec, 3))
        clip_dur = max(0.5, total_spans_duration(spans))

        fonts_dir = resolve_pinned_fonts_dir(cfg.renderer_fonts_dir)
        filter_spec, is_complex = build_ffmpeg_filtergraph(
            plan,
            out_w=out_w,
            out_h=out_h,
            ass_rel_path=effective_ass_rel,
            trim_start_sec=item.trim_start_sec,
            trim_end_sec=item.trim_end_sec,
            clip_dur_sec=clip_dur,
            fonts_dir=fonts_dir,
        )

        prefix: list[str] = []
        if shutil.which("nice"):
            prefix = ["nice", "-n", "10"]

        has_audio = self._has_audio_stream(raw_abs)

        cmd = [
            *prefix,
            self.ffmpeg_bin,
            "-y",
            "-ss",
            f"{ss_offset:.3f}",
            "-t",
            f"{clip_dur:.3f}",
            "-i",
            item.raw_path,
        ]
        if is_complex:
            cmd.extend(["-filter_complex", filter_spec, "-map", "[vout]"])
        else:
            cmd.extend(["-vf", filter_spec, "-map", "0:v:0"])

        if has_audio:
            cmd.extend(["-map", "0:a:0"])

        cmd.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                cfg.renderer_preset,
                "-crf",
                str(cfg.renderer_crf),
                "-threads",
                str(cfg.renderer_threads),
                "-pix_fmt",
                "yuv420p",
            ]
        )
        if has_audio:
            cmd.extend(
                [
                    "-af",
                    "loudnorm=I=-16:TP=-1.5:LRA=11",
                    "-ar",
                    "44100",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                ]
            )
        cmd.extend(["-movflags", "+faststart", mp4_rel])

        proc = self.cmd_runner(
            cmd,
            cwd=str(ctx.workspace.job_dir),
            capture_output=True,
            text=True,
            timeout=cfg.renderer_timeout_sec,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            snippet = detail[-400:] if len(detail) > 400 else detail
            raise RuntimeError(
                f"ffmpeg render failed for {item.clip_id} (exit {proc.returncode}): {snippet}"
            )

        if not mp4_abs.is_file() or mp4_abs.stat().st_size == 0:
            raise RuntimeError(
                f"ffmpeg finished for {item.clip_id} but '{mp4_rel}' is missing or empty"
            )

        if has_audio and not self._has_audio_stream(mp4_abs):
            raise RuntimeError(
                f"Rendered output for {item.clip_id} lost its audio stream during encode"
            )

        poster_rel = f"{stage_rel_dir}/{item.clip_id}.jpg"
        poster_path = self._extract_poster(
            ctx=ctx,
            mp4_rel=mp4_rel,
            poster_rel=poster_rel,
            clip_dur=clip_dur,
            prefix=prefix,
        )

        return RenderedClipItem(
            clip_id=item.clip_id,
            subtitle_path=f"output/{item.clip_id}.ass",
            output_path=f"output/{item.clip_id}.mp4",
            poster_path=f"output/{item.clip_id}.jpg" if poster_path is not None else None,
            duration_sec=clip_dur,
            file_size_bytes=mp4_abs.stat().st_size,
            billing_key=ctx.billing_keys.get(item.clip_id),
        )

    def _extract_poster(
        self,
        *,
        ctx: BlockContext,
        mp4_rel: str,
        poster_rel: str,
        clip_dur: float,
        prefix: list[str],
    ) -> str | None:
        """Extract one compact 9:16 JPEG poster from the rendered MP4 without failing the clip render."""
        sample_sec = round(min(0.5, max(0.0, clip_dur * 0.25)), 3)
        poster_abs = ctx.workspace.resolve_artifact_path(poster_rel)
        cmd = [
            *prefix,
            self.ffmpeg_bin,
            "-y",
            "-ss",
            f"{sample_sec:.3f}",
            "-i",
            mp4_rel,
            "-frames:v",
            "1",
            "-vf",
            "scale=360:-2",
            "-q:v",
            "4",
            poster_rel,
        ]
        try:
            proc = self.cmd_runner(
                cmd,
                cwd=str(ctx.workspace.job_dir),
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "").strip()[-240:]
                logger.warning(
                    "Poster extraction failed for %s (exit %s): %s",
                    poster_rel,
                    proc.returncode,
                    detail,
                )
                poster_abs.unlink(missing_ok=True)
                return None
            if not poster_abs.is_file() or poster_abs.stat().st_size == 0:
                logger.warning("Poster extraction produced empty output for %s", poster_rel)
                poster_abs.unlink(missing_ok=True)
                return None
            return poster_rel
        except Exception as exc:
            logger.warning("Poster extraction error for %s: %s", poster_rel, exc)
            poster_abs.unlink(missing_ok=True)
            return None
