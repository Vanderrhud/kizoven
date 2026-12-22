"""Live Block 1 (`ingestor`) adapter: Universal External URL (DNS Anti-SSRF), Metadata Treasures, & Audio-Always."""

from __future__ import annotations

import ipaddress
import json
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

import httpx

from app.tools.clipper.blocks.base import BlockAdapter, BlockContext
from app.tools.clipper.contracts.schemas import (
    CaptionCue,
    CoarseCaptionArtifact,
    HeatmapPeak,
    MetaArtifact,
    VideoChapter,
)
from app.platform.storage.workspace import extract_upload_filename

CommandRunner = Callable[..., subprocess.CompletedProcess[str]]
HttpGetter = Callable[[str, float], str]
DnsResolver = Callable[..., list[Any]]


class JobCancelledError(RuntimeError):
    """Raised when an in-flight ingestor subprocess is terminated due to job cancellation."""


def _terminate_process_group(proc: subprocess.Popen[Any], grace_sec: float = 3.0) -> None:
    """Terminate a subprocess and its entire process group (SIGTERM -> grace -> SIGKILL)."""
    pgid = proc.pid
    if proc.poll() is None:
        try:
            os.killpg(pgid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except OSError:
                return
        try:
            proc.wait(timeout=grace_sec)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass

    # Ensure any remaining child processes in the process group have exited
    pgrp_deadline = time.monotonic() + 0.5
    while True:
        try:
            os.killpg(pgid, 0)
        except (ProcessLookupError, PermissionError, OSError):
            return
        if time.monotonic() >= pgrp_deadline:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
            time.sleep(0.05)
            return
        time.sleep(0.05)


def _run_cancellable_subprocess(
    cmd: list[str],
    *,
    timeout_sec: int,
    cancel_check: Callable[[], bool] | None = None,
    poll_interval_sec: float = 0.25,
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess in its own process group with periodic cancellation and timeout checks."""
    if cancel_check and cancel_check():
        raise JobCancelledError("Subprocess aborted before launch: job was cancelled")

    with (
        tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as out_f,
        tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as err_f,
    ):
        proc = subprocess.Popen(
            cmd,
            stdout=out_f,
            stderr=err_f,
            start_new_session=True,
        )
        deadline = time.monotonic() + max(1, int(timeout_sec))
        try:
            while True:
                rc = proc.poll()
                if rc is not None:
                    break
                if cancel_check and cancel_check():
                    _terminate_process_group(proc)
                    raise JobCancelledError("Subprocess terminated: job was cancelled")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _terminate_process_group(proc)
                    raise subprocess.TimeoutExpired(cmd, timeout_sec)
                time.sleep(min(poll_interval_sec, remaining))
        except BaseException:
            if proc.poll() is None:
                _terminate_process_group(proc)
            raise

        out_f.seek(0)
        err_f.seek(0)
        return subprocess.CompletedProcess(
            cmd,
            proc.returncode,
            stdout=out_f.read(),
            stderr=err_f.read(),
        )

MIN_SOURCE_DURATION_SEC = 10.0
MAX_SOURCE_DURATION_SEC = 10800.0  # 3 hours hard guard
HEATMAP_PEAK_THRESHOLD = 0.75

YOUTUBE_HOSTS: frozenset[str] = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtu.be",
    }
)
FORBIDDEN_HOSTNAMES: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata",
    }
)
_NOISE_TAG_RE = re.compile(
    r"(\[(?:music|applause|laughter|cheering|audience[^\]]*|singing[^\]]*|sound[^\]]*|noise[^\]]*|inaudible[^\]]*)\]|\((?:music|applause|laughter|cheering|audience[^)]*|singing[^)]*)\)|[♪♫♬]+)",
    re.IGNORECASE,
)
_URL_IN_DESC_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)


def _default_ytdlp_bin() -> str:
    """Resolve yt-dlp inside the active Python environment first, then PATH."""
    venv_candidate = Path(sys.executable).parent / "yt-dlp"
    if venv_candidate.is_file():
        return str(venv_candidate)
    found = shutil.which("yt-dlp")
    return found or "yt-dlp"


def _default_http_get(
    url: str,
    timeout: float,
    *,
    dns_resolver: DnsResolver = socket.getaddrinfo,
    max_redirects: int = 5,
    client_factory: Callable[..., Any] | None = None,
) -> str:
    current_url = validate_safe_external_url(url, dns_resolver=dns_resolver)
    if client_factory is not None:
        client = client_factory(timeout=timeout, follow_redirects=False)
    else:
        client = httpx.Client(
            transport=httpx.HTTPTransport(local_address="0.0.0.0"),
            timeout=timeout,
            follow_redirects=False,
        )
    with client:
        for _ in range(max_redirects + 1):
            resp = client.get(current_url)
            if 300 <= resp.status_code < 400:
                location = resp.headers.get("location")
                if not location:
                    raise ValueError("Redirect response missing Location header")
                next_url = urljoin(current_url, location)
                current_url = validate_safe_external_url(next_url, dns_resolver=dns_resolver)
                continue
            resp.raise_for_status()
            return resp.text
    raise ValueError(f"Too many caption redirects (>{max_redirects})")


def _is_unsafe_ip(ip_str: str) -> bool:
    clean = ip_str.split("%", 1)[0]
    ip = ipaddress.ip_address(clean)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_safe_external_url(
    url: str, *, dns_resolver: DnsResolver = socket.getaddrinfo
) -> str:
    """Validate HTTP/HTTPS scheme and block SSRF targets resolving to private/loopback/link-local IPs."""
    raw = (url or "").strip()
    if not raw:
        raise ValueError("External URL must not be empty")
    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme '{scheme}': only http/https allowed")
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise ValueError("External URL must include a valid hostname")
    if hostname in FORBIDDEN_HOSTNAMES or hostname.endswith((".localhost", ".local", ".internal")):
        raise ValueError(f"Blocked unsafe SSRF hostname: {hostname}")

    # Direct IP literal check (avoids DNS call when host is already an IP)
    try:
        if _is_unsafe_ip(hostname):
            raise ValueError(f"Blocked unsafe SSRF target IP: {hostname}")
        return raw
    except ValueError as exc:
        if "Blocked unsafe SSRF" in str(exc):
            raise

    try:
        records = dns_resolver(hostname, None)
    except OSError as exc:
        raise ValueError(f"DNS resolution failed for '{hostname}': {exc}") from exc

    if not records:
        raise ValueError(f"No DNS records resolved for '{hostname}'")

    for rec in records:
        sockaddr = rec[4] if len(rec) >= 5 else None
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0])
        if _is_unsafe_ip(ip_str):
            raise ValueError(
                f"Blocked unsafe SSRF target IP ({ip_str}) for hostname '{hostname}'"
            )
    return raw


def normalize_external_url(url: str) -> str:
    """Strip playlist params (`list`, `index`, `start_radio`) ONLY on YouTube watch URLs."""
    parsed = urlsplit(url.strip())
    host = (parsed.hostname or "").lower()
    if host not in YOUTUBE_HOSTS:
        return url.strip()
    qs = parse_qs(parsed.query, keep_blank_values=False)
    if "list" in qs and ("v" in qs or host == "youtu.be"):
        for k in ("list", "index", "start_radio"):
            qs.pop(k, None)
        new_query = urlencode(qs, doseq=True)
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, new_query, parsed.fragment))
    return url.strip()


def extract_heatmap_peaks(
    info: dict[str, Any], *, threshold: float = HEATMAP_PEAK_THRESHOLD
) -> list[HeatmapPeak]:
    """Deterministically extract audience retention hotspots (`value >= 0.75`) from probe metadata."""
    raw = info.get("heatmap")
    if not isinstance(raw, list):
        return []
    peaks: list[HeatmapPeak] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item.get("start_time", 0.0))
            end = float(item.get("end_time", 0.0))
            val = float(item.get("value", 0.0))
        except (TypeError, ValueError):
            continue
        if val >= threshold and end > start >= 0.0:
            peaks.append(
                HeatmapPeak(
                    start_time=round(start, 3),
                    end_time=round(end, 3),
                    value=round(min(1.0, max(0.0, val)), 4),
                )
            )
    return peaks


def extract_chapters(info: dict[str, Any]) -> list[VideoChapter]:
    """Extract topic chapters from source probe metadata."""
    raw = info.get("chapters")
    if not isinstance(raw, list):
        return []
    chapters: list[VideoChapter] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        try:
            start = float(item.get("start_time", 0.0))
            end = float(item.get("end_time", 0.0))
        except (TypeError, ValueError):
            continue
        if end > start >= 0.0:
            chapters.append(
                VideoChapter(
                    start_time=round(start, 3),
                    end_time=round(end, 3),
                    title=title,
                )
            )
    return chapters


def clean_description_summary(description: Any, *, max_chars: int = 800) -> str | None:
    """Strip spam URLs and collapse excessive whitespace from source description."""
    if not isinstance(description, str) or not description.strip():
        return None
    no_urls = _URL_IN_DESC_RE.sub("", description)
    lines = [" ".join(line.split()) for line in no_urls.splitlines()]
    compact = "\n".join(line for line in lines if line).strip()
    if not compact:
        return None
    if len(compact) > max_chars:
        return compact[: max_chars - 3].rstrip() + "..."
    return compact


def select_original_audio_track(
    info: dict[str, Any],
) -> tuple[str, str | None, str | None]:
    """Select original non-dubbed audio track and return `(ytdlp_format, format_id, language)`."""
    formats = info.get("formats")
    if not isinstance(formats, list):
        return "bestaudio/best", None, None
    raw_native = str(info.get("language") or info.get("orig_language") or "").strip().lower()
    native_lang = raw_native if raw_native not in ("", "und", "none") else ""
    audio_only = [
        f
        for f in formats
        if isinstance(f, dict)
        and f.get("format_id")
        and (f.get("vcodec") == "none" or (f.get("acodec") and f.get("acodec") != "none" and not f.get("width")))
    ]
    if not audio_only:
        return "bestaudio/best", None, None

    def score_fmt(fmt: dict[str, Any]) -> tuple[int, float]:
        note = str(fmt.get("format_note") or "").lower()
        lang = str(fmt.get("language") or "").lower()
        is_dub = "dub" in note or "translated" in note
        is_orig = "original" in note or lang.endswith("-orig")
        matches_native = bool(native_lang and lang.split("-")[0] == native_lang.split("-")[0])
        abr = float(fmt.get("abr") or fmt.get("tbr") or 0.0)
        rank = 0
        if is_orig:
            rank = 3
        elif matches_native and not is_dub:
            rank = 2
        elif not is_dub:
            rank = 1
        return (rank, abr)

    best = max(audio_only, key=score_fmt)
    best_score = score_fmt(best)
    if best_score[0] >= 2:
        fmt_id = str(best["format_id"]).strip()
        raw_fmt_lang = str(best.get("language") or "").strip().lower()
        if raw_fmt_lang.endswith("-orig"):
            raw_fmt_lang = raw_fmt_lang[:-5]
        if raw_fmt_lang in ("", "und", "none", "orig"):
            raw_fmt_lang = native_lang
        selected_lang = raw_fmt_lang or None
        return f"{fmt_id}/bestaudio/best", fmt_id, selected_lang
    return "bestaudio/best", None, None


def select_original_audio_format(info: dict[str, Any]) -> str:
    """Prefer original non-dubbed audio track when a source exposes multiple dubbed tracks."""
    return select_original_audio_track(info)[0]


def strip_caption_noise(text: str) -> str:
    """Strip non-speech noise tags (`[MUSIC]`, `[AUDIENCE]`, `♪`) from caption cues."""
    cleaned = _NOISE_TAG_RE.sub(" ", text or "")
    return " ".join(cleaned.replace("\n", " ").split()).strip()


def _is_machine_translated_format(fmt: dict[str, Any]) -> bool:
    """Return True if a yt-dlp caption format URL is machine auto-translated (`tlang=`)."""
    url = str(fmt.get("url") or "").lower()
    if "tlang=" in url:
        return True
    name = str(fmt.get("name") or "").lower()
    if "auto-translated" in name:
        return True
    return False


def _find_valid_json3_url(formats: Any) -> str | None:
    if not isinstance(formats, list):
        return None
    for fmt in formats:
        if (
            isinstance(fmt, dict)
            and fmt.get("ext") == "json3"
            and fmt.get("url")
            and not _is_machine_translated_format(fmt)
        ):
            return str(fmt["url"])
    return None


def _matches_native_lang(track_lang: str, native_lang: str) -> bool:
    t_low = track_lang.lower().strip()
    n_low = native_lang.lower().strip()
    if not n_low or n_low in ("und", "auto"):
        return False
    n_base = n_low.split("-")[0].split("_")[0]
    t_base = t_low.split("-")[0].split("_")[0]
    return t_low == n_low or t_base == n_base or t_low == "orig" or t_low.endswith("-orig")


def _clean_lang_code(track_key: str, native_lang: str) -> str:
    low = track_key.lower().strip()
    if low.endswith("-orig"):
        low = low[:-5]
    if low in ("orig", "") and native_lang:
        return native_lang.split("-")[0]
    return low


def _order_native_keys(keys: list[str], native_lang: str) -> list[str]:
    matched = [k for k in keys if _matches_native_lang(k, native_lang)]

    def rank(k: str) -> tuple[int, str]:
        low = k.lower()
        if low.endswith("-orig") or low == "orig":
            return (0, low)
        if low == native_lang:
            return (1, low)
        return (2, low)

    return sorted(matched, key=rank)


def select_caption_track(info: dict[str, Any]) -> tuple[str, bool, str] | None:
    """Pick an authentic non-translated json3 caption track without `id`/`en` language bias."""
    raw_native = str(info.get("language") or info.get("orig_language") or "").strip()
    native_lang = raw_native.lower() if raw_native.lower() not in ("", "und", "none") else ""

    subtitles = info.get("subtitles") if isinstance(info.get("subtitles"), dict) else {}
    auto_caps = (
        info.get("automatic_captions")
        if isinstance(info.get("automatic_captions"), dict)
        else {}
    )

    if native_lang:
        for lang_key in _order_native_keys(list(subtitles.keys()), native_lang):
            url = _find_valid_json3_url(subtitles.get(lang_key))
            if url:
                return (_clean_lang_code(lang_key, native_lang), False, url)

        if len(subtitles) == 1:
            only_key = next(iter(subtitles.keys()))
            if only_key.lower() != "live_chat":
                url = _find_valid_json3_url(subtitles.get(only_key))
                if url:
                    return (_clean_lang_code(only_key, native_lang), False, url)

        for lang_key in _order_native_keys(list(auto_caps.keys()), native_lang):
            url = _find_valid_json3_url(auto_caps.get(lang_key))
            if url:
                return (_clean_lang_code(lang_key, native_lang), True, url)

        return None

    # Language-agnostic fallback when metadata does not declare `language`:
    # check manual subtitles first, then original auto-captions (`-orig`/`orig` prioritized).
    for tracks_by_lang, is_auto in ((subtitles, False), (auto_caps, True)):
        if not tracks_by_lang:
            continue
        langs = [k for k in tracks_by_lang.keys() if k.lower() != "live_chat"]
        ordered = sorted(
            langs,
            key=lambda k: (0 if (k.lower().endswith("-orig") or k.lower() == "orig") else 1, k.lower()),
        )
        for lang_key in ordered:
            url = _find_valid_json3_url(tracks_by_lang.get(lang_key))
            if url:
                return (_clean_lang_code(lang_key, ""), is_auto, url)
    return None


def parse_json3_captions(
    raw_data: dict[str, Any],
    *,
    language: str,
    is_auto_generated: bool,
    source_duration_sec: float = 0.0,
) -> CoarseCaptionArtifact | None:
    """Normalize json3 captions with noise stripping, anti-overlap cue clamping, and density check."""
    if not isinstance(raw_data, dict):
        return None
    events = raw_data.get("events")
    if not isinstance(events, list):
        return None
    raw_cues: list[tuple[float, float, str]] = []

    for event in events:
        if not isinstance(event, dict):
            continue
        segs = event.get("segs")
        if not isinstance(segs, list):
            continue
        text = "".join(
            str(seg.get("utf8") or "") for seg in segs if isinstance(seg, dict)
        )
        cleaned = strip_caption_noise(text)
        if not cleaned:
            continue

        raw_start = event.get("tStartMs")
        if raw_start is None or isinstance(raw_start, bool):
            continue
        try:
            start_ms = float(raw_start)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(start_ms):
            continue

        raw_dur = event.get("dDurationMs")
        if raw_dur is None or isinstance(raw_dur, bool):
            dur_ms = 0.0
        else:
            try:
                dur_ms = float(raw_dur)
            except (TypeError, ValueError):
                dur_ms = 0.0
            if not math.isfinite(dur_ms):
                dur_ms = 0.0

        start_sec = max(0.0, round(start_ms / 1000.0, 3))
        end_sec = round(max(start_sec + 0.1, (start_ms + max(dur_ms, 100.0)) / 1000.0), 3)
        raw_cues.append((start_sec, end_sec, cleaned))

    if not raw_cues:
        return None

    # Anti-overlap cue clamping: cues[i].end = min(cues[i].end, cues[i+1].start)
    raw_cues.sort(key=lambda c: (c[0], c[1]))
    clamped: list[tuple[float, float, str]] = []
    for idx, (s, e, txt) in enumerate(raw_cues):
        if idx + 1 < len(raw_cues):
            next_start = raw_cues[idx + 1][0]
            e = round(min(e, next_start), 3)
        if e > s:
            clamped.append((s, e, txt))

    if not clamped:
        return None

    # Minimum speech density check for longer videos (>= 30s)
    total_words = sum(len(c[2].split()) for c in clamped)
    total_chars = sum(len(c[2]) for c in clamped)
    if source_duration_sec >= 30.0 and (total_words < 5 or total_chars < 20):
        return None

    cues = [
        CaptionCue(id=f"S{idx:03d}", start=s, end=e, text=txt)
        for idx, (s, e, txt) in enumerate(clamped, start=1)
    ]
    return CoarseCaptionArtifact(
        source="youtube_caption",
        language=language,
        is_auto_generated=is_auto_generated,
        segments=cues,
    )


class LiveIngestorAdapter(BlockAdapter):
    """Live Block 1 adapter: Universal External URL (Anti-SSRF), Metadata Treasures, & Audio-Always."""

    block_name = "ingestor"
    adapter_name = "ytdlp_local_ingestor"
    description = (
        "Live ingestor: Universal External URL with DNS Anti-SSRF, deterministic metadata treasures "
        "(heatmap_peaks, chapters, dimensions), Audio-Always 01_audio.mp3, and optional contextual 01_captions.json"
    )
    mode = "live"
    required_artifacts = ()
    output_artifact = "01_meta.json"

    def __init__(
        self,
        *,
        cookies_path: Path | None = None,
        proxy: str = "",
        timeout_sec: int = 180,
        probe_timeout_sec: int = 25,
        min_duration_sec: float = MIN_SOURCE_DURATION_SEC,
        max_duration_sec: float = MAX_SOURCE_DURATION_SEC,
        ytdlp_bin: str | None = None,
        ffmpeg_bin: str = "ffmpeg",
        ffprobe_bin: str = "ffprobe",
        cmd_runner: CommandRunner = subprocess.run,
        http_get: HttpGetter = _default_http_get,
        dns_resolver: DnsResolver = socket.getaddrinfo,
    ) -> None:
        self.cookies_path = cookies_path
        self.proxy = proxy.strip()
        self.timeout_sec = timeout_sec
        self.probe_timeout_sec = max(1, int(probe_timeout_sec))
        self.min_duration_sec = float(min_duration_sec)
        self.max_duration_sec = float(max_duration_sec)
        self.ytdlp_bin = ytdlp_bin or _default_ytdlp_bin()
        self.ffmpeg_bin = ffmpeg_bin
        self.ffprobe_bin = ffprobe_bin
        self.cmd_runner = cmd_runner
        self.http_get = http_get
        self.dns_resolver = dns_resolver

    def run(self, ctx: BlockContext) -> MetaArtifact:
        if ctx.source_type == "uploaded_media":
            return self._ingest_uploaded_media(ctx)
        if ctx.source_type in ("youtube_url", "external_url"):
            return self._ingest_external_url(ctx)
        raise ValueError(f"Unsupported source_type: {ctx.source_type}")

    def _enforce_duration_guard(self, duration_sec: float) -> None:
        if duration_sec < self.min_duration_sec or duration_sec > self.max_duration_sec:
            raise RuntimeError(
                f"Source media duration ({duration_sec:.1f}s) is outside the allowed "
                f"{self.min_duration_sec:.0f}s..{self.max_duration_sec:.0f}s (3-hour) bounds."
            )

    def _resolve_uploaded_path(self, ctx: BlockContext) -> Path:
        safe_name = extract_upload_filename(ctx.source_uri, expected_job_id=ctx.job_id)
        ws_file = ctx.workspace.resolve_upload_path(safe_name)
        if ws_file.is_file():
            return ws_file
        raise FileNotFoundError(f"Uploaded media file not found: {ctx.source_uri}")

    def _ingest_uploaded_media(self, ctx: BlockContext) -> MetaArtifact:
        source_path = self._resolve_uploaded_path(ctx)
        duration_sec, width, height, has_audio = self._probe_local_media(
            source_path, cancel_check=ctx.cancel_check
        )
        self._enforce_duration_guard(duration_sec)
        if width is None or height is None or width <= 0 or height <= 0:
            raise RuntimeError(
                "AUDIO_ONLY_NOT_SUPPORTED: Uploaded media does not contain a valid video stream "
                "(audio-only files are not supported)."
            )

        audio_path: str | None = None
        if has_audio:
            audio_target = ctx.workspace.resolve_artifact_path("01_audio.mp3")
            self._extract_compressed_audio(
                source_path, audio_target, cancel_check=ctx.cancel_check
            )
            audio_path = "01_audio.mp3"

        meta = MetaArtifact(
            job_id=ctx.job_id,
            source_type="uploaded_media",
            source_uri=ctx.source_uri,
            title=ctx.title or source_path.stem,
            duration_sec=duration_sec,
            ingest_mode="audio_first",
            caption_path=None,
            audio_path=audio_path,
            detected_language=None,
            source_width=width,
            source_height=height,
        )
        ctx.workspace.write_json_artifact(self.output_artifact, meta)
        return meta

    def probe_external_url(
        self,
        raw_url: str,
        *,
        timeout_sec: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Validate URL with DNS Anti-SSRF, normalize YouTube playlists, and probe metadata via yt-dlp."""
        safe_url = validate_safe_external_url(raw_url, dns_resolver=self.dns_resolver)
        clean_url = normalize_external_url(safe_url)
        effective_timeout = (
            self.probe_timeout_sec if timeout_sec is None else max(1, int(timeout_sec))
        )
        info = self._probe_url_metadata(
            clean_url, timeout_sec=effective_timeout, cancel_check=cancel_check
        )
        if bool(info.get("is_live")) is True or str(info.get("live_status") or "") == "is_live":
            raise RuntimeError("Active livestreams are not supported by Auto-Clipper.")
        duration_sec = max(0.0, float(info.get("duration") or 0.0))
        self._enforce_duration_guard(duration_sec)
        return info

    def _ingest_external_url(self, ctx: BlockContext) -> MetaArtifact:
        safe_url = validate_safe_external_url(ctx.source_uri, dns_resolver=self.dns_resolver)
        clean_url = normalize_external_url(safe_url)
        info = self.probe_external_url(
            clean_url, timeout_sec=self.timeout_sec, cancel_check=ctx.cancel_check
        )

        resolved_title = ctx.title or str(info.get("title") or "Untitled Video")
        duration_sec = max(0.0, float(info.get("duration") or 0.0))

        raw_lang = str(info.get("language") or info.get("orig_language") or "").strip().lower()
        detected_lang = raw_lang if raw_lang not in ("", "und", "none") else None
        thumbnail_url = str(info.get("thumbnail") or "").strip() or None
        channel = str(info.get("channel") or info.get("uploader") or "").strip() or None
        width = int(info["width"]) if info.get("width") else None
        height = int(info["height"]) if info.get("height") else None
        heatmap_peaks = extract_heatmap_peaks(info)
        chapters = extract_chapters(info)
        desc_summary = clean_description_summary(info.get("description"))

        # Audio-Always (ADR-011): always extract 01_audio.mp3 when source has an audio track
        audio_target = ctx.workspace.resolve_artifact_path("01_audio.mp3")
        audio_fmt, selected_audio_fmt_id, selected_audio_lang = select_original_audio_track(info)
        has_extracted_audio = self._download_external_audio(
            ctx, clean_url, audio_target, audio_format=audio_fmt
        )

        # Optional contextual enrichment: fetch authentic non-translated native captions
        caption_path: str | None = None
        caption_artifact = self._try_fetch_captions(info, duration_sec=duration_sec)
        if caption_artifact is not None:
            ctx.workspace.write_json_artifact("01_captions.json", caption_artifact)
            caption_path = "01_captions.json"
            if not detected_lang and caption_artifact.language:
                detected_lang = caption_artifact.language

        meta = MetaArtifact(
            job_id=ctx.job_id,
            source_type=ctx.source_type,  # type: ignore[arg-type]
            source_uri=clean_url,
            title=resolved_title,
            duration_sec=duration_sec,
            ingest_mode="audio_first",
            caption_path=caption_path,
            audio_path="01_audio.mp3" if has_extracted_audio else None,
            detected_language=detected_lang,
            selected_audio_format=selected_audio_fmt_id,
            selected_audio_language=selected_audio_lang,
            thumbnail_url=thumbnail_url,
            channel=channel,
            source_width=width,
            source_height=height,
            description_summary=desc_summary,
            chapters=chapters,
            heatmap_peaks=heatmap_peaks,
        )
        ctx.workspace.write_json_artifact(self.output_artifact, meta)
        return meta

    def _ytdlp_base_args(self) -> list[str]:
        cmd = [self.ytdlp_bin, "--force-ipv4", "--no-playlist", "--no-warnings"]
        node_bin = shutil.which("node")
        if node_bin:
            cmd.extend(["--js-runtimes", f"node:{node_bin}"])
        if self.cookies_path and Path(self.cookies_path).is_file():
            cmd.extend(["--cookies", str(self.cookies_path)])
        if self.proxy:
            cmd.extend(["--proxy", self.proxy])
        return cmd

    def _probe_url_metadata(
        self,
        url: str,
        *,
        timeout_sec: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        cmd = [*self._ytdlp_base_args(), "--dump-single-json", url]
        proc = self._run_cmd(
            cmd,
            error_prefix="yt-dlp metadata probe failed",
            timeout_sec=self.probe_timeout_sec if timeout_sec is None else timeout_sec,
            cancel_check=cancel_check,
        )
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Invalid JSON returned by yt-dlp: {exc}") from exc
        if not isinstance(data, dict):
            raise RuntimeError("Unexpected metadata structure returned by yt-dlp")
        return data

    def _try_fetch_captions(
        self, info: dict[str, Any], *, duration_sec: float = 0.0
    ) -> CoarseCaptionArtifact | None:
        selected = select_caption_track(info)
        if selected is None:
            return None
        lang, is_auto, url = selected
        try:
            validate_safe_external_url(url, dns_resolver=self.dns_resolver)
            timeout = min(30.0, float(self.timeout_sec))
            if self.http_get is _default_http_get:
                body = _default_http_get(url, timeout, dns_resolver=self.dns_resolver)
            else:
                body = self.http_get(url, timeout)
            raw_json = json.loads(body)
            return parse_json3_captions(
                raw_json,
                language=lang,
                is_auto_generated=is_auto,
                source_duration_sec=duration_sec,
            )
        except Exception:
            return None

    def _download_external_audio(
        self,
        ctx: BlockContext,
        url: str,
        output_mp3: Path,
        *,
        audio_format: str = "bestaudio/best",
    ) -> bool:
        ctx.workspace.job_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix=".tmp_raw_audio_", dir=str(ctx.workspace.job_dir)
        ) as raw_dir_str:
            raw_dir = Path(raw_dir_str)
            raw_template = str(raw_dir / "_raw_audio.%(ext)s")
            cmd = [
                *self._ytdlp_base_args(),
                "-f",
                audio_format,
                "-o",
                raw_template,
                url,
            ]
            self._run_cmd(
                cmd,
                error_prefix="yt-dlp audio download failed",
                cancel_check=ctx.cancel_check,
            )

            candidates = sorted(
                p
                for p in raw_dir.glob("_raw_audio.*")
                if p.is_file() and p.suffix not in (".part", ".ytdl")
            )
            if not candidates:
                raise RuntimeError("yt-dlp completed but no raw audio file was created")
            raw_file = candidates[0]
            try:
                self._extract_compressed_audio(
                    raw_file, output_mp3, cancel_check=ctx.cancel_check
                )
                return True
            except RuntimeError as exc:
                msg = str(exc).lower()
                if "does not contain any stream" in msg or "matches no streams" in msg:
                    output_mp3.unlink(missing_ok=True)
                    return False
                raise

    def _probe_local_media(
        self,
        source_path: Path,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> tuple[float, int | None, int | None, bool]:
        cmd = [
            self.ffprobe_bin,
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,width,height",
            "-of",
            "json",
            str(source_path),
        ]
        proc = self._run_cmd(
            cmd, error_prefix="ffprobe media check failed", cancel_check=cancel_check
        )
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Could not parse JSON from ffprobe: {exc}") from exc

        raw_dur = (data.get("format") or {}).get("duration")
        try:
            duration_sec = max(0.0, round(float(raw_dur), 3))
        except (TypeError, ValueError) as exc:
            raise RuntimeError(f"Could not parse duration from ffprobe: '{raw_dur}'") from exc

        width: int | None = None
        height: int | None = None
        has_audio = False
        streams = data.get("streams") or []
        for stream in streams:
            if not isinstance(stream, dict):
                continue
            ctype = stream.get("codec_type")
            if ctype == "video" and width is None:
                if stream.get("width"):
                    width = int(stream["width"])
                if stream.get("height"):
                    height = int(stream["height"])
            elif ctype == "audio":
                has_audio = True
        # Backwards compatibility with minimal ffprobe test stubs returning only format.duration
        if not streams:
            has_audio = True
        return duration_sec, width, height, has_audio

    def _extract_compressed_audio(
        self,
        input_path: Path,
        output_mp3: Path,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        cmd = [
            self.ffmpeg_bin,
            "-y",
            "-i",
            str(input_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "32k",
            str(output_mp3),
        ]
        self._run_cmd(
            cmd, error_prefix="ffmpeg audio extraction failed", cancel_check=cancel_check
        )

    def _run_cmd(
        self,
        cmd: list[str],
        *,
        error_prefix: str,
        timeout_sec: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        effective_timeout = self.timeout_sec if timeout_sec is None else max(1, int(timeout_sec))
        if cancel_check and cancel_check():
            raise JobCancelledError(f"{error_prefix}: job was cancelled")
        try:
            if self.cmd_runner is subprocess.run:
                proc = _run_cancellable_subprocess(
                    cmd,
                    timeout_sec=effective_timeout,
                    cancel_check=cancel_check,
                )
            else:
                proc = self.cmd_runner(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=effective_timeout,
                    check=False,
                )
        except JobCancelledError:
            raise
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"{error_prefix} timed out after {effective_timeout}s"
            ) from exc
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            snippet = detail[-400:] if len(detail) > 400 else detail
            raise RuntimeError(f"{error_prefix} (exit {proc.returncode}): {snippet}")
        return proc
