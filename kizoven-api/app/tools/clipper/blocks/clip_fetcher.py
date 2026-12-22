"""Live Block 4 (`clip_fetcher`) adapter: Frame-Accurate Slicing, Multi-Span Jump-Cut Stitching, `ffprobe` Validation, & 3-Tier Self-Healing."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from app.tools.clipper.blocks.base import BlockAdapter, BlockContext
from app.platform.config import Settings, get_settings
from app.tools.clipper.contracts.schemas import (
    ClipCandidate,
    ClipSpan,
    ClipsPlanArtifact,
    MetaArtifact,
    RawClipItem,
    RawClipsArtifact,
    SkippedClipItem,
    apply_clip_trim_overrides,
    total_spans_duration,
)
from app.platform.storage.workspace import extract_upload_filename

CommandRunner = Callable[..., subprocess.CompletedProcess[str]]
SMART_CACHE_MIN_DURATION_SEC = 300.0
SMART_CACHE_MAX_DURATION_SEC = 5400.0
SMART_CACHE_MIN_PRIMARY_CLIPS = 4
SMART_CACHE_MIN_FREE_BYTES = int(2.5 * 1024 * 1024 * 1024)
MULTI_SPAN_MIN_PART_DURATION_SEC = 0.5
MULTI_SPAN_MAX_PART_DRIFT_SEC = 0.5
MULTI_SPAN_PART_DRIFT_RATIO = 0.25
_SAFE_AUDIO_FORMAT_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_SAFE_AUDIO_LANG_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")


def _sanitize_audio_format_id(fmt_id: str | None) -> str | None:
    if not fmt_id:
        return None
    cleaned = fmt_id.strip()
    if not cleaned or not _SAFE_AUDIO_FORMAT_RE.fullmatch(cleaned):
        return None
    return cleaned


def _sanitize_audio_language(lang: str | None) -> str | None:
    if not lang:
        return None
    cleaned = lang.strip().lower()
    if cleaned.endswith("-orig"):
        cleaned = cleaned[:-5]
    if (
        not cleaned
        or cleaned in ("und", "none", "orig")
        or not _SAFE_AUDIO_LANG_RE.fullmatch(cleaned)
    ):
        return None
    return cleaned


def _build_audio_locked_format_prefix(
    max_height: int,
    *,
    selected_audio_format: str | None = None,
    selected_audio_language: str | None = None,
) -> str:
    """Build yt-dlp format selector prefix preferring the ingested original audio track."""
    safe_fmt = _sanitize_audio_format_id(selected_audio_format)
    safe_lang = _sanitize_audio_language(selected_audio_language)
    parts: list[str] = []
    if safe_fmt:
        parts.extend(
            [
                f"bestvideo[height<={max_height}][vcodec^=avc1]+{safe_fmt}",
                f"bestvideo[height<={max_height}]+{safe_fmt}",
                f"bv*+{safe_fmt}",
            ]
        )
    if safe_lang:
        parts.extend(
            [
                f"bestvideo[height<={max_height}][vcodec^=avc1]+bestaudio[language^={safe_lang}]",
                f"bestvideo[height<={max_height}]+bestaudio[language^={safe_lang}]",
            ]
        )
    return ("/".join(parts) + "/") if parts else ""


def _default_ytdlp_bin() -> str:
    venv_candidate = Path(sys.executable).parent / "yt-dlp"
    if venv_candidate.is_file():
        return str(venv_candidate)
    found = shutil.which("yt-dlp")
    return found or "yt-dlp"


def compute_buffered_window(
    *,
    trim_start_sec: float,
    trim_end_sec: float,
    duration_sec: float,
    buffer_sec: float = 0.0,
) -> tuple[float, float, float, float]:
    """Compute exact frame-accurate `(buffer_start, buffer_end, trim_start, trim_end)` with strict EOF clamping.

    Per ADR-008 & ADR-013, keyframe-shifting `±5s` buffers are eliminated so every sliced raw clip
    starts at exact clip-local `0.000s` (`buffer_start_sec == trim_start_sec` and `buffer_end_sec == trim_end_sec`).
    """
    del buffer_sec
    eff_trim_start = max(0.0, round(trim_start_sec, 3))
    eff_trim_end = max(eff_trim_start + 0.5, round(trim_end_sec, 3))

    if duration_sec > 0.0:
        eff_trim_end = round(min(duration_sec, eff_trim_end), 3)
        if eff_trim_start >= eff_trim_end:
            eff_trim_start = round(max(0.0, eff_trim_end - 1.0), 3)

    return eff_trim_start, eff_trim_end, eff_trim_start, eff_trim_end


def clamp_clip_spans(
    spans: list[ClipSpan], duration_sec: float
) -> list[ClipSpan]:
    """Clamp every span `[start, end]` strictly within `[0.0, duration_sec]`."""
    clamped: list[ClipSpan] = []
    for sp in spans:
        s, e, _, _ = compute_buffered_window(
            trim_start_sec=sp.start,
            trim_end_sec=sp.end,
            duration_sec=duration_sec,
        )
        if e > s:
            clamped.append(ClipSpan(start=s, end=e, segment_ids=list(sp.segment_ids)))
    return clamped


class LiveClipFetcherAdapter(BlockAdapter):
    """Live Block 4 adapter with frame-accurate slicing, jump-cut stitching, `ffprobe` validation, & 3-Tier Self-Healing."""

    block_name = "clip_fetcher"
    adapter_name = "ytdlp_ffmpeg_clip_fetcher"
    description = (
        "Live frame-accurate clip fetcher: --force-keyframes-at-cuts / exact trim 0.0s..clip_dur, "
        "multi-span jump-cut stitching, ffprobe stream validation, and 3-Tier Self-Healing"
    )
    mode = "live"
    required_artifacts = ("01_meta.json", "03_clips_plan.json")
    output_artifact = "04_clips_raw.json"

    def __init__(
        self,
        *,
        settings_provider: Callable[[], Settings] = get_settings,
        ytdlp_bin: str | None = None,
        ffmpeg_bin: str = "ffmpeg",
        ffprobe_bin: str = "ffprobe",
        cmd_runner: CommandRunner = subprocess.run,
        disk_usage_fn: Callable[[str | Path], Any] = shutil.disk_usage,
    ) -> None:
        self.settings_provider = settings_provider
        self.ytdlp_bin = ytdlp_bin or _default_ytdlp_bin()
        self.ffmpeg_bin = ffmpeg_bin
        self.ffprobe_bin = ffprobe_bin
        self.cmd_runner = cmd_runner
        self.disk_usage_fn = disk_usage_fn

    @staticmethod
    def _effective_output_resolution(ctx: BlockContext) -> str:
        if (
            ctx.target_clip_id is not None
            and ctx.clip_overrides is not None
            and ctx.clip_overrides.output_resolution is not None
        ):
            return ctx.clip_overrides.output_resolution.strip().lower()
        return (ctx.job_config.output_resolution or "720p").strip().lower()

    @classmethod
    def _effective_max_height(cls, ctx: BlockContext, cfg: Settings) -> int:
        res = cls._effective_output_resolution(ctx)
        target_h = 720 if res == "720p" else 1080
        return max(360, min(int(cfg.clip_max_height), target_h))

    @staticmethod
    def _is_source_cache_allowed(ctx: BlockContext) -> bool:
        if ctx.allow_source_cache is not None:
            return bool(ctx.allow_source_cache)
        return os.environ.get("AUTOCLIPPER_ALLOW_SOURCE_CACHE", "").strip() == "1"

    def _should_use_smart_source_cache(
        self,
        *,
        ctx: BlockContext,
        meta: MetaArtifact,
        primary_count: int,
    ) -> bool:
        if not self._is_source_cache_allowed(ctx):
            return False
        if ctx.target_clip_id is not None:
            return False
        if meta.source_type not in ("youtube_url", "external_url"):
            return False
        dur = float(meta.duration_sec or 0.0)
        if dur <= SMART_CACHE_MIN_DURATION_SEC or dur > SMART_CACHE_MAX_DURATION_SEC:
            return False
        if primary_count < SMART_CACHE_MIN_PRIMARY_CLIPS:
            return False
        try:
            usage = self.disk_usage_fn(str(ctx.workspace.job_dir))
            return int(getattr(usage, "free", 0)) >= SMART_CACHE_MIN_FREE_BYTES
        except Exception:
            return False

    def _download_smart_source_cache(
        self,
        *,
        url: str,
        cache_dir: Path,
        max_height: int,
        cfg: Settings,
        selected_audio_format: str | None = None,
        selected_audio_language: str | None = None,
    ) -> Path | None:
        """Download external source once into an out-of-workspace temp dir for fast local slicing."""
        audio_prefix = _build_audio_locked_format_prefix(
            max_height,
            selected_audio_format=selected_audio_format,
            selected_audio_language=selected_audio_language,
        )
        fmt = (
            f"{audio_prefix}"
            f"bestvideo[height<={max_height}][vcodec^=avc1]+bestaudio[ext=m4a]/"
            f"bv*[height<={max_height}]+ba/bv*+ba/b"
        )
        out_template = str(cache_dir / "source_full.%(ext)s")
        cmd = [
            self.ytdlp_bin,
            "--force-ipv4",
            "--no-playlist",
            "--no-warnings",
            "--retries",
            "3",
            "--fragment-retries",
            "3",
            "-f",
            fmt,
            "--merge-output-format",
            "mp4",
            "-o",
            out_template,
        ]
        node_bin = shutil.which("node")
        if node_bin:
            cmd.extend(["--js-runtimes", f"node:{node_bin}"])
        if cfg.ytdlp_cookies_path and Path(cfg.ytdlp_cookies_path).is_file():
            cmd.extend(["--cookies", str(cfg.ytdlp_cookies_path)])
        if cfg.ytdlp_proxy.strip():
            cmd.extend(["--proxy", cfg.ytdlp_proxy.strip()])
        cmd.append(url)

        dl_timeout = max(int(cfg.clip_fetcher_timeout_sec), 600)
        try:
            self._run_cmd(
                cmd,
                timeout=dl_timeout,
                error_prefix="Smart Source Cache full download failed",
            )
        except Exception:
            return None

        candidates = [
            p
            for p in sorted(cache_dir.glob("source_full.*"))
            if p.is_file() and not p.name.endswith(".part")
        ]
        if not candidates:
            return None
        chosen = candidates[0]
        probe = self._probe_clip_streams(chosen)
        if not probe.get("has_video") or float(probe.get("duration_sec") or 0.0) <= 0.5:
            return None
        return chosen

    def run(self, ctx: BlockContext) -> RawClipsArtifact:
        existing_raw_artifact = (
            ctx.workspace.read_json_artifact(self.output_artifact, RawClipsArtifact)
            if ctx.target_clip_id and ctx.workspace.has_artifact(self.output_artifact)
            else None
        )
        cfg = self.settings_provider()
        meta = ctx.workspace.read_json_artifact("01_meta.json", MetaArtifact)
        eff_res = self._effective_output_resolution(ctx)
        if eff_res == "1080p" and meta.source_height is not None and meta.source_height < 1080:
            raise ValueError(
                f"Source video resolution does not support honest 1080p export "
                f"(source_height={meta.source_height})"
            )
        plan = ctx.workspace.read_json_artifact("03_clips_plan.json", ClipsPlanArtifact)
        ctx.workspace.clips_raw_dir.mkdir(parents=True, exist_ok=True)

        selected_ids = ctx.job_config.selected_clip_ids
        is_review_selection = selected_ids is not None and ctx.target_clip_id is None

        if ctx.target_clip_id:
            primary_clips = [c for c in plan.clips if c.clip_id == ctx.target_clip_id]
            if not primary_clips:
                raise RuntimeError(
                    f"Target clip_id '{ctx.target_clip_id}' not found in 03_clips_plan.json"
                )
            reserve_clips: list[ClipCandidate] = []
            primary_limit = len(primary_clips)
        elif is_review_selection:
            wanted = set(selected_ids or [])
            primary_clips = [c for c in plan.clips if c.clip_id in wanted]
            if not primary_clips:
                raise RuntimeError(
                    f"selected_clip_ids {list(selected_ids or [])!r} matched no clips in 03_clips_plan.json"
                )
            reserve_clips = []
            primary_limit = len(primary_clips)
        else:
            primary_limit = max(
                1,
                int(plan.target_max_clips or ctx.job_config.max_clips or len(plan.clips)),
            )
            primary_clips = list(plan.clips[:primary_limit])
            reserve_clips = list(plan.clips[primary_limit:])

        items: list[RawClipItem] = []
        skipped: list[SkippedClipItem] = []

        eff_max_height = self._effective_max_height(ctx, cfg)
        existing_by_id = (
            {c.clip_id: c for c in existing_raw_artifact.clips}
            if existing_raw_artifact is not None
            else {}
        )
        cache_tmp_dir: tempfile.TemporaryDirectory[str] | None = None
        cached_source_path: Path | None = None
        resolved_streams: list[str] | None = None

        # Fast-path inward trim reuse: if targeted single-span clip fits inside its existing
        # buffered raw file (and meets effective resolution), avoid network/ffmpeg refetching.
        pre_reused_by_id: dict[str, RawClipItem] = {}
        if (
            ctx.target_clip_id is not None
            and ctx.clip_overrides is not None
            and (
                ctx.clip_overrides.trim_start_sec is not None
                or ctx.clip_overrides.trim_end_sec is not None
            )
            and len(primary_clips) == 1
        ):
            reused = self._try_reuse_buffered_raw_clip(
                ctx=ctx,
                meta=meta,
                clip=primary_clips[0],
                existing_item=existing_by_id.get(primary_clips[0].clip_id),
                eff_res=eff_res,
            )
            if reused is not None:
                pre_reused_by_id[reused.clip_id] = reused

        try:
            if not pre_reused_by_id and self._should_use_smart_source_cache(
                ctx=ctx, meta=meta, primary_count=len(primary_clips)
            ):
                cache_tmp_dir = tempfile.TemporaryDirectory(
                    prefix=".tmp_src_cache_", dir=ctx.workspace.job_dir
                )
                cached_source_path = self._download_smart_source_cache(
                    url=meta.source_uri,
                    cache_dir=Path(cache_tmp_dir.name),
                    max_height=eff_max_height,
                    cfg=cfg,
                    selected_audio_format=meta.selected_audio_format,
                    selected_audio_language=meta.selected_audio_language,
                )
                if cached_source_path is None:
                    cache_tmp_dir.cleanup()
                    cache_tmp_dir = None

            if (
                not pre_reused_by_id
                and cached_source_path is None
                and meta.source_type in ("youtube_url", "external_url")
                and primary_clips
            ):
                resolved_streams = self._resolve_external_stream_urls(
                    meta.source_uri,
                    cfg,
                    max_height=eff_max_height,
                    selected_audio_format=meta.selected_audio_format,
                    selected_audio_language=meta.selected_audio_language,
                )

            is_local_disk_slice = (
                cached_source_path is not None or meta.source_type == "uploaded_media"
            )
            cpu_count = os.cpu_count() or 2
            if is_local_disk_slice and cpu_count >= 4:
                slice_workers = min(4, len(primary_clips))
                ffmpeg_threads = 1
            else:
                slice_workers = min(2, len(primary_clips))
                ffmpeg_threads = 2

            def _process_one(clip: ClipCandidate) -> tuple[RawClipItem | None, SkippedClipItem | None]:
                if clip.clip_id in pre_reused_by_id:
                    return pre_reused_by_id[clip.clip_id], None

                raw_spans = clip.spans or [
                    ClipSpan(start=clip.start, end=clip.end, segment_ids=list(clip.segment_ids))
                ]
                if ctx.target_clip_id == clip.clip_id and ctx.clip_overrides is not None:
                    raw_spans = apply_clip_trim_overrides(
                        raw_spans,
                        ctx.clip_overrides,
                        source_duration_sec=meta.duration_sec,
                    )
                clamped_spans = clamp_clip_spans(raw_spans, meta.duration_sec)
                if not clamped_spans:
                    return None, SkippedClipItem(
                        clip_id=clip.clip_id,
                        reason="Clip spans became empty after EOF clamping",
                    )

                rel_path = f"clips_raw/{clip.clip_id}.mp4"
                out_path = ctx.workspace.resolve_artifact_path(rel_path)
                try:
                    with tempfile.TemporaryDirectory(
                        dir=ctx.workspace.clips_raw_dir, prefix=f".tmp_fetch_{clip.clip_id}_"
                    ) as stage_dir_str:
                        staged_mp4 = Path(stage_dir_str) / f"{clip.clip_id}.mp4"
                        physical_dur = self._fetch_and_heal_clip(
                            ctx=ctx,
                            meta=meta,
                            clip=clip,
                            spans=clamped_spans,
                            target_mp4=staged_mp4,
                            cfg=cfg,
                            resolved_streams=resolved_streams,
                            cached_source_path=cached_source_path,
                            max_height=eff_max_height,
                            ffmpeg_threads=ffmpeg_threads,
                        )
                        final_probe = self._probe_clip_streams(staged_mp4)
                        # Lock duration to physical ffprobe duration when shorter than requested
                        requested_dur = total_spans_duration(clamped_spans)
                        eff_spans = self._clamp_spans_to_physical_duration(
                            clamped_spans, physical_dur
                        )
                        eff_start = eff_spans[0].start
                        eff_end = (
                            eff_spans[-1].end
                            if len(eff_spans) > 1
                            else round(eff_start + min(requested_dur, physical_dur), 3)
                        )
                        if eff_end <= eff_start:
                            eff_end = round(eff_start + max(0.5, physical_dur), 3)

                        item = RawClipItem(
                            clip_id=clip.clip_id,
                            raw_path=rel_path,
                            buffer_start_sec=eff_start,
                            buffer_end_sec=eff_end,
                            trim_start_sec=eff_start,
                            trim_end_sec=eff_end,
                            spans=eff_spans,
                            video_width=final_probe.get("width"),
                            video_height=final_probe.get("height"),
                        )
                        os.replace(staged_mp4, out_path)
                    return item, None
                except Exception as exc:
                    # Tier 3: Isolate failed clip without failing remaining healthy clips
                    if ctx.target_clip_id is None:
                        out_path.unlink(missing_ok=True)
                    return None, SkippedClipItem(clip_id=clip.clip_id, reason=str(exc))

            if len(primary_clips) > 1 and self.cmd_runner is subprocess.run:
                with ThreadPoolExecutor(max_workers=max(1, slice_workers)) as pool:
                    results = list(pool.map(_process_one, primary_clips))
            else:
                results = [_process_one(c) for c in primary_clips]

            for ok_item, skip_item in results:
                if ok_item is not None:
                    items.append(ok_item)
                elif skip_item is not None:
                    skipped.append(skip_item)

            # Silent Reserve Pool replacement (Auto Mode only): pull backups sequentially if any primary failed
            if reserve_clips and len(items) < primary_limit:
                for res_clip in reserve_clips:
                    if len(items) >= primary_limit:
                        break
                    ok_item, skip_item = _process_one(res_clip)
                    if ok_item is not None:
                        items.append(ok_item)
                    elif skip_item is not None:
                        skipped.append(skip_item)
        finally:
            if cache_tmp_dir is not None:
                cache_tmp_dir.cleanup()

        if not items:
            reasons = "; ".join(f"{s.clip_id}: {s.reason}" for s in skipped)
            raise RuntimeError(f"All clips failed during Block 4 clip_fetcher: {reasons}")

        if existing_raw_artifact is not None:
            updated_by_id = {it.clip_id: it for it in items}
            merged_clips = [
                updated_by_id.get(c.clip_id, c) for c in existing_raw_artifact.clips
            ]
            seen_ids = {c.clip_id for c in merged_clips}
            for it in items:
                if it.clip_id not in seen_ids:
                    merged_clips.append(it)
            merged_skipped = [
                s for s in existing_raw_artifact.skipped_clips if s.clip_id not in updated_by_id
            ]
            artifact = RawClipsArtifact(
                fetcher_adapter=self.adapter_name,
                clips=merged_clips,
                skipped_clips=merged_skipped,
            )
        else:
            artifact = RawClipsArtifact(
                fetcher_adapter=self.adapter_name,
                clips=items,
                skipped_clips=skipped,
            )
        ctx.workspace.write_json_artifact(self.output_artifact, artifact)
        return artifact

    def _try_reuse_buffered_raw_clip(
        self,
        *,
        ctx: BlockContext,
        meta: MetaArtifact,
        clip: ClipCandidate,
        existing_item: RawClipItem | None,
        eff_res: str,
    ) -> RawClipItem | None:
        """Reuse an existing single-span buffered raw clip when inward trim fits within its bounds."""
        if existing_item is None or ctx.clip_overrides is None:
            return None
        if len(existing_item.spans) > 1:
            return None

        raw_spans = clip.spans or [
            ClipSpan(start=clip.start, end=clip.end, segment_ids=list(clip.segment_ids))
        ]
        trimmed_spans = apply_clip_trim_overrides(
            raw_spans,
            ctx.clip_overrides,
            source_duration_sec=meta.duration_sec,
        )
        clamped_spans = clamp_clip_spans(trimmed_spans, meta.duration_sec)
        if len(clamped_spans) != 1:
            return None

        req_start = clamped_spans[0].start
        req_end = clamped_spans[0].end
        if (
            req_start < existing_item.buffer_start_sec - 1e-3
            or req_end > existing_item.buffer_end_sec + 1e-3
        ):
            return None

        existing_mp4 = ctx.workspace.resolve_artifact_path(existing_item.raw_path)
        probe = self._probe_clip_streams(existing_mp4)
        if not probe.get("has_video"):
            return None
        expects_audio = bool(meta.audio_path)
        if expects_audio and not probe.get("has_audio"):
            return None

        eff_width = probe.get("width") or existing_item.video_width
        eff_height = probe.get("height") or existing_item.video_height
        if eff_res == "1080p" and (eff_height is None or eff_height < 1080):
            return None

        needed_end_offset = req_end - existing_item.buffer_start_sec
        physical_dur = float(probe.get("duration_sec") or 0.0)
        if physical_dur + 0.1 < needed_end_offset:
            return None

        return RawClipItem(
            clip_id=clip.clip_id,
            raw_path=existing_item.raw_path,
            buffer_start_sec=existing_item.buffer_start_sec,
            buffer_end_sec=existing_item.buffer_end_sec,
            trim_start_sec=req_start,
            trim_end_sec=req_end,
            spans=clamped_spans,
            video_width=eff_width,
            video_height=eff_height,
        )

    @staticmethod
    def _clamp_spans_to_physical_duration(
        spans: list[ClipSpan], physical_dur: float
    ) -> list[ClipSpan]:
        if physical_dur <= 0.5 or len(spans) > 1:
            return spans
        sp = spans[0]
        req_dur = sp.end - sp.start
        if physical_dur < req_dur - 0.05:
            new_end = round(sp.start + max(0.5, physical_dur), 3)
            return [ClipSpan(start=sp.start, end=new_end, segment_ids=list(sp.segment_ids))]
        return spans

    def _fetch_and_heal_clip(
        self,
        *,
        ctx: BlockContext,
        meta: MetaArtifact,
        clip: ClipCandidate,
        spans: list[ClipSpan],
        target_mp4: Path,
        cfg: Settings,
        resolved_streams: list[str] | None = None,
        cached_source_path: Path | None = None,
        max_height: int | None = None,
        ffmpeg_threads: int = 2,
    ) -> float:
        """Fetch/slice clip spans, validate with ffprobe, and run Tier 1 & Tier 2 self-healing."""
        initial_err: Exception | None = None
        try:
            self._acquire_clip_spans(
                ctx=ctx,
                meta=meta,
                clip_id=clip.clip_id,
                spans=spans,
                target_mp4=target_mp4,
                cfg=cfg,
                fallback_format=False,
                resolved_streams=resolved_streams,
                cached_source_path=cached_source_path,
                max_height=max_height,
                ffmpeg_threads=ffmpeg_threads,
            )
        except Exception as exc:
            initial_err = exc

        probe = self._probe_clip_streams(target_mp4) if target_mp4.is_file() else None

        # Tier 1: Format fallback + lightweight libx264/aac transcode repair
        if initial_err is not None or not probe or not probe["has_video"] or probe["duration_sec"] <= 0.5:
            target_mp4.unlink(missing_ok=True)
            self._acquire_clip_spans(
                ctx=ctx,
                meta=meta,
                clip_id=clip.clip_id,
                spans=spans,
                target_mp4=target_mp4,
                cfg=cfg,
                fallback_format=True,
                resolved_streams=None,
                cached_source_path=None,
                max_height=max_height,
                ffmpeg_threads=ffmpeg_threads,
            )
            probe = self._probe_clip_streams(target_mp4)
            if not probe["has_video"] or probe["duration_sec"] <= 0.5:
                raise RuntimeError(
                    f"Tier 1 repair failed for {clip.clip_id}: invalid video stream or duration ({probe['duration_sec']}s)"
                )

        expects_audio = bool(meta.audio_path)

        # Tier 2: Audio injection from `01_audio.mp3` when source has audio but raw slice lost audio stream
        if expects_audio and not probe["has_audio"]:
            audio_rel = meta.audio_path or "01_audio.mp3"
            if ctx.workspace.has_artifact(audio_rel):
                audio_src = ctx.workspace.resolve_artifact_path(audio_rel)
                self._inject_audio_from_master(
                    video_mp4=target_mp4,
                    master_audio=audio_src,
                    spans=spans,
                    timeout=cfg.clip_fetcher_timeout_sec,
                )
                probe = self._probe_clip_streams(target_mp4)

        audio_ok = probe["has_audio"] if expects_audio else True
        if not probe["has_video"] or not audio_ok or probe["duration_sec"] <= 0.5:
            raise RuntimeError(
                f"ffprobe validation failed for {clip.clip_id} "
                f"(video={probe['has_video']}, audio={probe['has_audio']}, dur={probe['duration_sec']}s)"
            )
        return float(probe["duration_sec"])

    def _acquire_clip_spans(
        self,
        *,
        ctx: BlockContext,
        meta: MetaArtifact,
        clip_id: str,
        spans: list[ClipSpan],
        target_mp4: Path,
        cfg: Settings,
        fallback_format: bool,
        resolved_streams: list[str] | None = None,
        cached_source_path: Path | None = None,
        max_height: int | None = None,
        ffmpeg_threads: int = 2,
    ) -> None:
        work_dir = target_mp4.parent
        if cached_source_path is not None and not fallback_format:
            source_input = str(cached_source_path)
            if len(spans) == 1:
                self._slice_uploaded_segment(
                    source_input=source_input,
                    start_sec=spans[0].start,
                    end_sec=spans[0].end,
                    target_mp4=target_mp4,
                    cfg=cfg,
                    ffmpeg_threads=ffmpeg_threads,
                )
            else:
                part_files: list[Path] = []
                try:
                    for idx, sp in enumerate(spans):
                        part_path = work_dir / f"{clip_id}_span_{idx}.mp4"
                        self._slice_uploaded_segment(
                            source_input=source_input,
                            start_sec=sp.start,
                            end_sec=sp.end,
                            target_mp4=part_path,
                            cfg=cfg,
                            ffmpeg_threads=ffmpeg_threads,
                        )
                        part_files.append(part_path)
                    self._concat_span_files(
                        part_files, target_mp4, cfg.clip_fetcher_timeout_sec, spans=spans
                    )
                finally:
                    for pf in part_files:
                        pf.unlink(missing_ok=True)
            return

        if meta.source_type in ("youtube_url", "external_url"):
            if len(spans) == 1:
                if resolved_streams and not fallback_format:
                    self._slice_remote_streams(
                        stream_urls=resolved_streams,
                        start_sec=spans[0].start,
                        end_sec=spans[0].end,
                        target_mp4=target_mp4,
                        cfg=cfg,
                    )
                else:
                    self._fetch_external_section(
                        url=meta.source_uri,
                        clip_id=clip_id,
                        start_sec=spans[0].start,
                        end_sec=spans[0].end,
                        clips_dir=work_dir,
                        target_mp4=target_mp4,
                        cfg=cfg,
                        fallback_format=fallback_format,
                        max_height=max_height,
                        selected_audio_format=meta.selected_audio_format,
                        selected_audio_language=meta.selected_audio_language,
                    )
            else:
                part_files = []
                try:
                    for idx, sp in enumerate(spans):
                        part_path = work_dir / f"{clip_id}_span_{idx}.mp4"
                        if resolved_streams and not fallback_format:
                            self._slice_remote_streams(
                                stream_urls=resolved_streams,
                                start_sec=sp.start,
                                end_sec=sp.end,
                                target_mp4=part_path,
                                cfg=cfg,
                            )
                        else:
                            self._fetch_external_section(
                                url=meta.source_uri,
                                clip_id=f"{clip_id}_span_{idx}",
                                start_sec=sp.start,
                                end_sec=sp.end,
                                clips_dir=work_dir,
                                target_mp4=part_path,
                                cfg=cfg,
                                fallback_format=fallback_format,
                                max_height=max_height,
                                selected_audio_format=meta.selected_audio_format,
                                selected_audio_language=meta.selected_audio_language,
                            )
                        part_files.append(part_path)
                    self._concat_span_files(
                        part_files, target_mp4, cfg.clip_fetcher_timeout_sec, spans=spans
                    )
                finally:
                    for pf in part_files:
                        pf.unlink(missing_ok=True)
        elif meta.source_type == "uploaded_media":
            source_input = self._resolve_media_input(ctx, meta.source_uri)
            if len(spans) == 1:
                self._slice_uploaded_segment(
                    source_input=source_input,
                    start_sec=spans[0].start,
                    end_sec=spans[0].end,
                    target_mp4=target_mp4,
                    cfg=cfg,
                    ffmpeg_threads=ffmpeg_threads,
                )
            else:
                part_files = []
                try:
                    for idx, sp in enumerate(spans):
                        part_path = work_dir / f"{clip_id}_span_{idx}.mp4"
                        self._slice_uploaded_segment(
                            source_input=source_input,
                            start_sec=sp.start,
                            end_sec=sp.end,
                            target_mp4=part_path,
                            cfg=cfg,
                            ffmpeg_threads=ffmpeg_threads,
                        )
                        part_files.append(part_path)
                    self._concat_span_files(
                        part_files, target_mp4, cfg.clip_fetcher_timeout_sec, spans=spans
                    )
                finally:
                    for pf in part_files:
                        pf.unlink(missing_ok=True)
        else:
            raise ValueError(f"Unsupported source_type: {meta.source_type}")

    def _probe_clip_streams(self, mp4_path: Path) -> dict[str, Any]:
        if not mp4_path.is_file() or mp4_path.stat().st_size == 0:
            return {
                "has_video": False,
                "has_audio": False,
                "duration_sec": 0.0,
                "width": None,
                "height": None,
            }
        cmd = [
            self.ffprobe_bin,
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,width,height",
            "-of",
            "json",
            str(mp4_path),
        ]
        proc = self.cmd_runner(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            return {
                "has_video": False,
                "has_audio": False,
                "duration_sec": 0.0,
                "width": None,
                "height": None,
            }
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return {
                "has_video": False,
                "has_audio": False,
                "duration_sec": 0.0,
                "width": None,
                "height": None,
            }

        streams = data.get("streams") or []
        has_video = any(
            isinstance(s, dict) and s.get("codec_type") == "video" for s in streams
        )
        has_audio = any(
            isinstance(s, dict) and s.get("codec_type") == "audio" for s in streams
        )
        video_width: int | None = None
        video_height: int | None = None
        for s in streams:
            if isinstance(s, dict) and s.get("codec_type") == "video":
                try:
                    w = int(s.get("width") or 0)
                    h = int(s.get("height") or 0)
                    if w > 0:
                        video_width = w
                    if h > 0:
                        video_height = h
                except (TypeError, ValueError):
                    pass
                break
        raw_dur = (data.get("format") or {}).get("duration")
        try:
            dur = max(0.0, round(float(raw_dur), 3))
        except (TypeError, ValueError):
            dur = 0.0
        return {
            "has_video": has_video,
            "has_audio": has_audio,
            "duration_sec": dur,
            "width": video_width,
            "height": video_height,
        }

    def _inject_audio_from_master(
        self,
        *,
        video_mp4: Path,
        master_audio: Path,
        spans: list[ClipSpan],
        timeout: int,
    ) -> None:
        """Tier 2 Self-Healing: slice matching spans from `01_audio.mp3` and mux into silent video."""
        tmp_out = video_mp4.with_suffix(".healed.mp4")
        try:
            if len(spans) == 1:
                sp = spans[0]
                dur = max(0.5, sp.end - sp.start)
                cmd = [
                    self.ffmpeg_bin,
                    "-y",
                    "-i",
                    str(video_mp4),
                    "-ss",
                    f"{sp.start:.3f}",
                    "-t",
                    f"{dur:.3f}",
                    "-i",
                    str(master_audio),
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                    "-shortest",
                    "-movflags",
                    "+faststart",
                    str(tmp_out),
                ]
            else:
                ac_parts = [
                    f"[1:a]atrim=start={sp.start:.3f}:end={sp.end:.3f},asetpts=PTS-STARTPTS[a{i}]"
                    for i, sp in enumerate(spans)
                ]
                ac_inputs = "".join(f"[a{i}]" for i in range(len(spans)))
                af_complex = ";".join(ac_parts) + f";{ac_inputs}concat=n={len(spans)}:v=0:a=1[aout]"
                cmd = [
                    self.ffmpeg_bin,
                    "-y",
                    "-i",
                    str(video_mp4),
                    "-i",
                    str(master_audio),
                    "-filter_complex",
                    af_complex,
                    "-map",
                    "0:v:0",
                    "-map",
                    "[aout]",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                    "-shortest",
                    "-movflags",
                    "+faststart",
                    str(tmp_out),
                ]
            self._run_cmd(cmd, timeout=timeout, error_prefix="Tier 2 audio injection failed")
            tmp_out.replace(video_mp4)
        finally:
            tmp_out.unlink(missing_ok=True)

    def _validate_span_parts(
        self, part_files: list[Path], spans: list[ClipSpan] | None = None
    ) -> list[dict[str, Any]]:
        """Probe every span part file and verify video presence and physical duration bounds."""
        if not part_files:
            raise RuntimeError("No span part files provided for multi-span stitch")
        if spans is not None and len(part_files) != len(spans):
            raise RuntimeError(
                f"Multi-span part count mismatch: got {len(part_files)} files for {len(spans)} spans"
            )

        probes: list[dict[str, Any]] = []
        for idx, pf in enumerate(part_files):
            probe = self._probe_clip_streams(pf)
            if not probe.get("has_video"):
                raise RuntimeError(
                    f"Span part {idx} ({pf.name}) has no valid video stream"
                )
            part_dur = float(probe.get("duration_sec") or 0.0)
            if part_dur <= 0.0:
                raise RuntimeError(
                    f"Span part {idx} ({pf.name}) has invalid duration ({part_dur}s)"
                )
            if spans is not None:
                sp = spans[idx]
                expected_dur = round(max(0.0, sp.end - sp.start), 3)
                if (
                    expected_dur >= MULTI_SPAN_MIN_PART_DURATION_SEC
                    and part_dur < MULTI_SPAN_MIN_PART_DURATION_SEC
                ):
                    raise RuntimeError(
                        f"Span part {idx} ({pf.name}) physical duration {part_dur:.3f}s "
                        f"is below minimum {MULTI_SPAN_MIN_PART_DURATION_SEC:.3f}s "
                        f"(expected {expected_dur:.3f}s)"
                    )
                max_drift = min(
                    MULTI_SPAN_MAX_PART_DRIFT_SEC,
                    max(0.25, round(expected_dur * MULTI_SPAN_PART_DRIFT_RATIO, 3)),
                )
                if abs(part_dur - expected_dur) > max_drift:
                    raise RuntimeError(
                        f"Span part {idx} ({pf.name}) physical duration {part_dur:.3f}s "
                        f"diverges from expected {expected_dur:.3f}s (max drift {max_drift:.3f}s)"
                    )
            elif part_dur < MULTI_SPAN_MIN_PART_DURATION_SEC:
                raise RuntimeError(
                    f"Span part {idx} ({pf.name}) physical duration {part_dur:.3f}s "
                    f"is below minimum {MULTI_SPAN_MIN_PART_DURATION_SEC:.3f}s"
                )
            probes.append(probe)
        return probes

    def _concat_span_files(
        self,
        part_files: list[Path],
        target_mp4: Path,
        timeout: int,
        *,
        spans: list[ClipSpan] | None = None,
    ) -> None:
        """Seamlessly stitch multiple frame-accurate jump-cut spans into one MP4."""
        part_probes = self._validate_span_parts(part_files, spans=spans)
        include_audio = all(bool(p.get("has_audio")) for p in part_probes)

        cmd: list[str] = [self.ffmpeg_bin, "-y"]
        for pf in part_files:
            cmd.extend(["-i", str(pf)])
        k = len(part_files)
        if include_audio:
            concat_in = "".join(f"[{i}:v:0][{i}:a:0]" for i in range(k))
            fg = f"{concat_in}concat=n={k}:v=1:a=1[vout][aout]"
            map_and_audio_args = [
                "-map",
                "[vout]",
                "-map",
                "[aout]",
            ]
            audio_codec_args = [
                "-c:a",
                "aac",
                "-b:a",
                "128k",
            ]
        else:
            concat_in = "".join(f"[{i}:v:0]" for i in range(k))
            fg = f"{concat_in}concat=n={k}:v=1:a=0[vout]"
            map_and_audio_args = [
                "-map",
                "[vout]",
            ]
            audio_codec_args = []

        cmd.extend(
            [
                "-filter_complex",
                fg,
                *map_and_audio_args,
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                *audio_codec_args,
                "-movflags",
                "+faststart",
                str(target_mp4),
            ]
        )
        self._run_cmd(cmd, timeout=timeout, error_prefix="ffmpeg multi-span stitch failed")

    def _resolve_media_input(self, ctx: BlockContext, source_uri: str) -> str:
        """Resolve uploaded media synced into the job's upload directory."""
        safe_name = extract_upload_filename(source_uri, expected_job_id=ctx.job_id)
        ws_file = ctx.workspace.resolve_upload_path(safe_name)
        if ws_file.is_file():
            return str(ws_file)
        raise FileNotFoundError(f"Uploaded media source not found: {source_uri}")

    def _resolve_external_stream_urls(
        self,
        url: str,
        cfg: Settings,
        *,
        max_height: int | None = None,
        selected_audio_format: str | None = None,
        selected_audio_language: str | None = None,
    ) -> list[str] | None:
        """Resolve direct HTTPS video/audio stream URLs ONCE via `yt-dlp -g` for all clips."""
        max_h = max_height or cfg.clip_max_height
        audio_prefix = _build_audio_locked_format_prefix(
            max_h,
            selected_audio_format=selected_audio_format,
            selected_audio_language=selected_audio_language,
        )
        fmt = (
            f"{audio_prefix}"
            f"bestvideo[height<={max_h}][vcodec^=avc1][protocol^=http]+bestaudio[ext=m4a][protocol^=http]/"
            f"bestvideo[height<={max_h}][vcodec^=avc1]+bestaudio[ext=m4a]/"
            f"best[height<={max_h}][ext=mp4][protocol^=http]/"
            f"best[height<={max_h}][ext=mp4]/bv*[height<={max_h}]+ba/bv*+ba/b"
        )
        cmd = [
            self.ytdlp_bin,
            "--force-ipv4",
            "--no-playlist",
            "--no-warnings",
            "-f",
            fmt,
            "-g",
        ]
        node_bin = shutil.which("node")
        if node_bin:
            cmd.extend(["--js-runtimes", f"node:{node_bin}"])
        if cfg.ytdlp_cookies_path and Path(cfg.ytdlp_cookies_path).is_file():
            cmd.extend(["--cookies", str(cfg.ytdlp_cookies_path)])
        if cfg.ytdlp_proxy.strip():
            cmd.extend(["--proxy", cfg.ytdlp_proxy.strip()])
        cmd.append(url)
        try:
            proc = self.cmd_runner(
                cmd,
                capture_output=True,
                text=True,
                timeout=min(60, cfg.clip_fetcher_timeout_sec),
                check=False,
            )
            if proc.returncode != 0:
                return None
            urls = [
                line.strip()
                for line in (proc.stdout or "").splitlines()
                if line.strip().startswith(("http://", "https://"))
            ]
            return urls[:2] if urls else None
        except Exception:
            return None

    def _slice_remote_streams(
        self,
        *,
        stream_urls: list[str],
        start_sec: float,
        end_sec: float,
        target_mp4: Path,
        cfg: Settings,
    ) -> None:
        """Frame-accurate ultrafast FFmpeg slice directly from resolved HTTPS stream URLs."""
        if target_mp4.exists():
            target_mp4.unlink()
        duration = max(0.5, round(end_sec - start_sec, 3))
        cmd: list[str] = [
            self.ffmpeg_bin,
            "-y",
            "-v",
            "error",
            "-reconnect",
            "1",
            "-reconnect_streamed",
            "1",
            "-reconnect_delay_max",
            "5",
            "-ss",
            f"{start_sec:.3f}",
            "-t",
            f"{duration:.3f}",
            "-i",
            stream_urls[0],
        ]
        if len(stream_urls) >= 2:
            cmd.extend(
                [
                    "-reconnect",
                    "1",
                    "-reconnect_streamed",
                    "1",
                    "-reconnect_delay_max",
                    "5",
                    "-ss",
                    f"{start_sec:.3f}",
                    "-t",
                    f"{duration:.3f}",
                    "-i",
                    stream_urls[1],
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                ]
            )
        cmd.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
                "-threads",
                "2",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                str(target_mp4),
            ]
        )
        self._run_cmd(
            cmd,
            timeout=cfg.clip_fetcher_timeout_sec,
            error_prefix="ffmpeg direct remote stream slice failed",
        )

    def _fetch_external_section(
        self,
        *,
        url: str,
        clip_id: str,
        start_sec: float,
        end_sec: float,
        clips_dir: Path,
        target_mp4: Path,
        cfg: Settings,
        fallback_format: bool = False,
        max_height: int | None = None,
        selected_audio_format: str | None = None,
        selected_audio_language: str | None = None,
    ) -> None:
        if target_mp4.exists():
            target_mp4.unlink()

        section = f"*{start_sec:.3f}-{end_sec:.3f}"
        max_h = max_height or cfg.clip_max_height
        safe_fmt = _sanitize_audio_format_id(selected_audio_format)
        audio_prefix = _build_audio_locked_format_prefix(
            max_h,
            selected_audio_format=selected_audio_format,
            selected_audio_language=selected_audio_language,
        )
        if safe_fmt:
            adaptive_fmt = f"bv*[height<={max_h}]+{safe_fmt}/bv*[height<={max_h}]+ba/bv*+{safe_fmt}/bv*+ba/b"
            universal_fmt = f"bv*+{safe_fmt}/bv*+ba/b"
        else:
            adaptive_fmt = f"bv*[height<={max_h}]+ba/bv*+ba/b"
            universal_fmt = "bv*+ba/b"
        if fallback_format:
            fmt = adaptive_fmt
        else:
            fmt = (
                f"{audio_prefix}"
                f"bestvideo[height<={max_h}][vcodec^=avc1][protocol^=http]+bestaudio[ext=m4a][protocol^=http]/"
                f"bestvideo[height<={max_h}][vcodec^=avc1]+bestaudio[ext=m4a]/"
                f"best[height<={max_h}][ext=mp4][protocol^=http]/"
                f"best[height<={max_h}][ext=mp4]/{adaptive_fmt}"
            )
        out_template = str(clips_dir / f"{clip_id}.%(ext)s")

        def _build_section_cmd(selected_fmt: str) -> list[str]:
            c = [
                self.ytdlp_bin,
                "--force-ipv4",
                "--no-playlist",
                "--no-warnings",
                "--retries",
                "3",
                "--fragment-retries",
                "3",
                "--sleep-requests",
                "1",
                "--download-sections",
                section,
                "--force-keyframes-at-cuts",
                "-f",
                selected_fmt,
                "--merge-output-format",
                "mp4",
                "-o",
                out_template,
            ]
            node_bin = shutil.which("node")
            if node_bin:
                c.extend(["--js-runtimes", f"node:{node_bin}"])
            if cfg.ytdlp_cookies_path and Path(cfg.ytdlp_cookies_path).is_file():
                c.extend(["--cookies", str(cfg.ytdlp_cookies_path)])
            if cfg.ytdlp_proxy.strip():
                c.extend(["--proxy", cfg.ytdlp_proxy.strip()])
            c.append(url)
            return c

        current_fmt = fmt
        last_exc: Exception | None = None
        for attempt in range(1, 4):
            cmd = _build_section_cmd(current_fmt)
            try:
                self._run_cmd(
                    cmd,
                    timeout=cfg.clip_fetcher_timeout_sec,
                    error_prefix=f"yt-dlp section download failed for {clip_id}",
                )
                last_exc = None
                break
            except RuntimeError as exc:
                last_exc = exc
                err_low = str(exc).lower()
                if attempt < 3 and "requested format is not available" in err_low:
                    current_fmt = adaptive_fmt if current_fmt != adaptive_fmt else universal_fmt
                    continue
                if attempt < 3 and (
                    "403" in str(exc) or "429" in str(exc) or "Forbidden" in str(exc)
                ):
                    time.sleep(3.0 * attempt)
                    continue
                raise
        if last_exc is not None:
            raise last_exc

        if not target_mp4.is_file():
            alt_files = [
                p
                for p in sorted(clips_dir.glob(f"{clip_id}.*"))
                if p.is_file() and p != target_mp4
            ]
            if alt_files:
                self._transcode_repair_to_mp4(
                    alt_files[0], target_mp4, cfg.clip_fetcher_timeout_sec
                )
                alt_files[0].unlink(missing_ok=True)
        elif fallback_format:
            # Force lightweight libx264/aac transcode repair on Tier 1 fallback
            repaired = target_mp4.with_suffix(".repaired.mp4")
            try:
                self._transcode_repair_to_mp4(
                    target_mp4, repaired, cfg.clip_fetcher_timeout_sec
                )
                repaired.replace(target_mp4)
            finally:
                repaired.unlink(missing_ok=True)

    def _slice_uploaded_segment(
        self,
        *,
        source_input: str,
        start_sec: float,
        end_sec: float,
        target_mp4: Path,
        cfg: Settings,
        ffmpeg_threads: int = 2,
    ) -> None:
        """Frame-accurate FFmpeg slice (`0.000s..dur`) for uploaded or locally cached media."""
        duration = max(0.5, round(end_sec - start_sec, 3))
        lower_input = source_input.split("?", 1)[0].lower()
        is_audio_only = lower_input.endswith((".mp3", ".wav", ".m4a", ".opus", ".ogg"))
        threads_str = str(max(1, int(ffmpeg_threads)))

        if is_audio_only:
            encode_cmd = [
                self.ffmpeg_bin,
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"color=c=black:s=640x360:d={duration:.3f}",
                "-ss",
                f"{start_sec:.3f}",
                "-t",
                f"{duration:.3f}",
                "-i",
                source_input,
                "-shortest",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-threads",
                threads_str,
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                str(target_mp4),
            ]
        else:
            encode_cmd = [
                self.ffmpeg_bin,
                "-y",
                "-ss",
                f"{start_sec:.3f}",
                "-t",
                f"{duration:.3f}",
                "-i",
                source_input,
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-threads",
                threads_str,
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                str(target_mp4),
            ]
        self._run_cmd(
            encode_cmd,
            timeout=cfg.clip_fetcher_timeout_sec,
            error_prefix="ffmpeg frame-accurate segment slice failed",
        )

    def _transcode_repair_to_mp4(self, src: Path, dst: Path, timeout: int) -> None:
        cmd = [
            self.ffmpeg_bin,
            "-y",
            "-i",
            str(src),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(dst),
        ]
        self._run_cmd(cmd, timeout=timeout, error_prefix="ffmpeg Tier 1 transcode repair failed")

    def _run_cmd(
        self, cmd: list[str], *, timeout: int, error_prefix: str
    ) -> subprocess.CompletedProcess[str]:
        try:
            proc = self.cmd_runner(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"{error_prefix}: timed out after {timeout}s") from None
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            snippet = detail[-400:] if len(detail) > 400 else detail
            raise RuntimeError(f"{error_prefix} (exit {proc.returncode}): {snippet}")
        return proc
