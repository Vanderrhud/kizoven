"""Unit and integration tests for Live Block 1 (`ingestor`): Universal URL Anti-SSRF, Metadata Treasures, & Audio-Always."""

import json
import shutil
import socket
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.tools.clipper.blocks.base import BlockContext
from app.tools.clipper.blocks.ingestor import (
    LiveIngestorAdapter,
    _default_http_get,
    clean_description_summary,
    extract_chapters,
    extract_heatmap_peaks,
    normalize_external_url,
    parse_json3_captions,
    select_caption_track,
    select_original_audio_format,
    validate_safe_external_url,
)
from app.tools.clipper.contracts.schemas import CoarseCaptionArtifact, MetaArtifact
from app.platform.storage.workspace import InvalidArtifactPathError, JobWorkspace


def _fake_public_dns(host: str, port: Any = None) -> list[Any]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]


def _generate_sample_media(target: Path, duration_sec: float = 11.0) -> Path:
    """Create a tiny real MP4 file with sine-wave audio using system ffmpeg."""
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=black:s=320x180:d={duration_sec}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration_sec}",
            "-shortest",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(target),
        ],
        check=True,
        capture_output=True,
    )
    return target


def test_anti_ssrf_and_youtube_only_url_normalization() -> None:
    # Reject non-HTTP schemes
    with pytest.raises(ValueError, match="scheme"):
        validate_safe_external_url("file:///etc/passwd")

    # Reject loopback, private, and cloud metadata IPs
    for bad_ip in ("127.0.0.1", "10.0.0.1", "192.168.1.5", "169.254.169.254", "::1"):
        with pytest.raises(ValueError, match="SSRF"):
            validate_safe_external_url(
                "https://evil.example/video",
                dns_resolver=lambda h, p=None, ip=bad_ip: [
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))
                ],
            )

    with pytest.raises(ValueError, match="SSRF"):
        validate_safe_external_url("http://localhost:8000/api/health")

    # Public IP passes
    assert (
        validate_safe_external_url(
            "https://vimeo.com/123456", dns_resolver=_fake_public_dns
        )
        == "https://vimeo.com/123456"
    )

    # YouTube playlist params stripped ONLY on YouTube hosts
    yt_clean = normalize_external_url(
        "https://www.youtube.com/watch?v=abc123&list=PL999&index=2"
    )
    assert "v=abc123" in yt_clean and "list=" not in yt_clean

    non_yt = normalize_external_url("https://example.org/watch?v=1&list=keepme")
    assert "list=keepme" in non_yt


def test_caption_anti_tlang_noise_stripping_and_overlap_clamping() -> None:
    info_en_with_tlang = {
        "language": "en",
        "subtitles": {},
        "automatic_captions": {
            "id": [
                {
                    "ext": "json3",
                    "url": "https://www.youtube.com/api/timedtext?v=abc&lang=en&tlang=id&fmt=json3",
                }
            ],
            "en": [
                {
                    "ext": "json3",
                    "url": "https://www.youtube.com/api/timedtext?v=abc&lang=en&fmt=json3",
                }
            ],
        },
    }
    assert select_caption_track(info_en_with_tlang) == (
        "en",
        True,
        "https://www.youtube.com/api/timedtext?v=abc&lang=en&fmt=json3",
    )

    # Only tlang tracks -> returns None
    info_only_tlang = {
        "language": "ja",
        "subtitles": {},
        "automatic_captions": {
            "en": [{"ext": "json3", "url": "https://yt.test/cap?tlang=en"}]
        },
    }
    assert select_caption_track(info_only_tlang) is None

    # Noise tag stripping + anti-overlap clamping
    raw_json3 = {
        "events": [
            {"tStartMs": 500, "dDurationMs": 3000, "segs": [{"utf8": "[MUSIC] ♪"}]},
            {"tStartMs": 1000, "dDurationMs": 4000, "segs": [{"utf8": "Hello everyone welcome"}]},
            {"tStartMs": 3000, "dDurationMs": 2000, "segs": [{"utf8": "to the show! [AUDIENCE CHEERING]"}]},
        ]
    }
    artifact = parse_json3_captions(
        raw_json3, language="en", is_auto_generated=False, source_duration_sec=20.0
    )
    assert artifact is not None
    assert len(artifact.segments) == 2
    assert artifact.segments[0].text == "Hello everyone welcome"
    assert artifact.segments[0].end == 3.0  # clamped to next cue's start!
    assert artifact.segments[1].text == "to the show!"
    assert "AUDIENCE" not in artifact.segments[1].text


@pytest.mark.parametrize(
    ("location", "error", "request_count"),
    [
        ("http://127.0.0.1/cap", "Blocked unsafe SSRF", 1),
        ("http://169.254.169.254/cap", "Blocked unsafe SSRF", 1),
        ("http://captions.internal/cap", "Blocked unsafe SSRF", 1),
        ("https://private-dns.example/cap", "Blocked unsafe SSRF", 1),
        ("/cap", r"Too many caption redirects \(>5\)", 6),
        (None, "Redirect response missing Location header", 1),
    ],
)
def test_caption_fetch_rejects_unsafe_redirects_and_degrades(
    monkeypatch: pytest.MonkeyPatch, location: str | None, error: str, request_count: int,
) -> None:
    url = "https://captions.example/cap"
    requested: list[str] = []

    def dns_resolver(host: str, port: Any = None) -> list[Any]:
        if host == "private-dns.example":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 0))]
        return _fake_public_dns(host, port)

    def handle_request(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        headers = {"location": location} if location is not None else {}
        return httpx.Response(302, headers=headers)

    client_type = httpx.Client

    def client_factory(**kwargs: Any) -> httpx.Client:
        assert kwargs["follow_redirects"] is False
        kwargs["transport"] = httpx.MockTransport(handle_request)
        return client_type(**kwargs)

    with pytest.raises(ValueError, match=error):
        _default_http_get(url, 1.0, dns_resolver=dns_resolver, client_factory=client_factory)
    assert requested == [url] * request_count

    requested.clear()
    monkeypatch.setattr(httpx, "Client", client_factory)
    adapter = LiveIngestorAdapter(dns_resolver=dns_resolver)
    info = {"subtitles": {"en": [{"ext": "json3", "url": url}]}}
    assert adapter._try_fetch_captions(info) is None
    assert requested == [url] * request_count


def test_caption_fetch_parses_captions_after_public_redirects(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "https://captions.example/start"
    requested: list[str] = []
    resolved: list[str] = []

    def dns_resolver(host: str, port: Any = None) -> list[Any]:
        resolved.append(host)
        return _fake_public_dns(host, port)

    def handle_request(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "/next"})
        if request.url.path == "/next":
            return httpx.Response(302, headers={"location": "https://cdn.example/captions"})
        return httpx.Response(200, json={
            "events": [{"tStartMs": 1000, "dDurationMs": 2000, "segs": [{"utf8": "Hello there"}]}]
        })

    client_type = httpx.Client

    def client_factory(**kwargs: Any) -> httpx.Client:
        assert kwargs["follow_redirects"] is False
        kwargs["transport"] = httpx.MockTransport(handle_request)
        return client_type(**kwargs)

    monkeypatch.setattr(httpx, "Client", client_factory)
    adapter = LiveIngestorAdapter(dns_resolver=dns_resolver)
    info = {"subtitles": {"en": [{"ext": "json3", "url": url}]}}
    captions = adapter._try_fetch_captions(info, duration_sec=10.0)
    assert isinstance(captions, CoarseCaptionArtifact)
    assert captions.segments[0].text == "Hello there"
    assert requested == [url, "https://captions.example/next", "https://cdn.example/captions"]
    assert resolved == ["captions.example", "captions.example", "captions.example", "cdn.example"]


def test_metadata_treasure_extractors_and_original_audio_selector() -> None:
    info = {
        "language": "ja",
        "description": "Watch now https://spam.link/promo\n\nGreat live concert performance.\nwww.affiliate.test",
        "heatmap": [
            {"start_time": 0.0, "end_time": 10.0, "value": 0.4},
            {"start_time": 45.0, "end_time": 60.0, "value": 0.91},
            {"start_time": 120.0, "end_time": 135.0, "value": 0.78},
        ],
        "chapters": [
            {"start_time": 0.0, "end_time": 60.0, "title": "Opening"},
            {"start_time": 60.0, "end_time": 180.0, "title": "Main Set"},
        ],
        "formats": [
            {"format_id": "251-dub", "vcodec": "none", "acodec": "opus", "language": "en", "format_note": "English dubbed", "abr": 160},
            {"format_id": "251-orig", "vcodec": "none", "acodec": "opus", "language": "ja", "format_note": "Japanese original", "abr": 128},
        ],
    }
    peaks = extract_heatmap_peaks(info)
    assert len(peaks) == 2
    assert peaks[0].value == 0.91

    chaps = extract_chapters(info)
    assert [c.title for c in chaps] == ["Opening", "Main Set"]

    desc = clean_description_summary(info["description"])
    assert desc is not None
    assert "Great live concert performance." in desc
    assert "http" not in desc
    assert "www.affiliate.test" not in desc

    assert select_original_audio_format(info) == "251-orig/bestaudio/best"


def test_external_url_audio_always_extracts_audio_treasures_and_context_captions(
    tmp_path: Path,
) -> None:
    ws = JobWorkspace(tmp_path, "job_ext_always")
    ws.ensure_dirs()

    fake_info = {
        "title": "Live Stage Performance",
        "duration": 1850,
        "width": 1920,
        "height": 1080,
        "language": "en",
        "thumbnail": "https://img.example/thumb.jpg",
        "channel": "Stage TV",
        "description": "Live concert recording https://promo.example/buy",
        "heatmap": [{"start_time": 100.0, "end_time": 130.0, "value": 0.89}],
        "chapters": [{"start_time": 0.0, "end_time": 300.0, "title": "Intro Song"}],
        "automatic_captions": {
            "en": [{"ext": "json3", "url": "https://captions.example/en.json3"}]
        },
    }
    fake_json3 = {
        "events": [
            {"tStartMs": 1000, "dDurationMs": 2500, "segs": [{"utf8": "Welcome everybody to the live stage tonight!"}]},
            {"tStartMs": 4000, "dDurationMs": 2500, "segs": [{"utf8": "Are you ready for the next song?"}]},
        ]
    }

    def fake_cmd(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "--dump-single-json" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(fake_info), stderr="")
        if "-f" in cmd:
            out_tpl = cmd[cmd.index("-o") + 1]
            raw_wav = Path(out_tpl.replace("%(ext)s", "wav"))
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0", str(raw_wav)],
                check=True,
                capture_output=True,
            )
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.run(cmd, **kwargs)

    adapter = LiveIngestorAdapter(
        cmd_runner=fake_cmd,
        http_get=lambda url, timeout: json.dumps(fake_json3),
        dns_resolver=_fake_public_dns,
    )
    ctx = BlockContext(
        job_id="job_ext_always",
        source_type="external_url",
        source_uri="https://www.youtube.com/watch?v=demo123&list=PL000",
        title=None,
        workspace=ws,
    )
    meta = adapter.run(ctx)

    # Audio-Always: ALWAYS audio_first + 01_audio.mp3 AND optional 01_captions.json
    assert meta.ingest_mode == "audio_first"
    assert meta.audio_path == "01_audio.mp3"
    assert meta.caption_path == "01_captions.json"
    assert meta.source_width == 1920
    assert meta.source_height == 1080
    assert len(meta.heatmap_peaks) == 1
    assert len(meta.chapters) == 1
    assert meta.description_summary == "Live concert recording"
    assert "list=" not in meta.source_uri
    assert ws.has_artifact("01_audio.mp3")
    assert ws.has_artifact("01_captions.json")
    captions = ws.read_json_artifact("01_captions.json", CoarseCaptionArtifact)
    assert len(captions.segments) == 2


def test_external_url_rejects_livestream_too_short_and_too_long(tmp_path: Path) -> None:
    ws = JobWorkspace(tmp_path, "job_guards")
    ws.ensure_dirs()
    ctx = BlockContext(
        job_id="job_guards",
        source_type="external_url",
        source_uri="https://example.com/watch/live",
        title=None,
        workspace=ws,
    )

    for info, expected_match in (
        ({"title": "Live", "duration": 60, "is_live": True}, "livestream"),
        ({"title": "Too Short", "duration": 4.0, "is_live": False}, "10s..10800s"),
        ({"title": "Too Long", "duration": 15000.0, "is_live": False}, "10s..10800s"),
    ):
        adapter = LiveIngestorAdapter(
            cmd_runner=lambda cmd, payload=info, **kw: subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps(payload), stderr=""
            ),
            dns_resolver=_fake_public_dns,
        )
        with pytest.raises(RuntimeError, match=expected_match):
            adapter.run(ctx)


def test_uploaded_media_real_ffmpeg_and_missing_file(tmp_path: Path) -> None:
    sample_mp4 = _generate_sample_media(tmp_path / "sample_talk.mp4", duration_sec=11.0)
    ws_up = JobWorkspace(tmp_path / "jobs", "job_upload_01")
    ws_up.ensure_dirs()
    shutil.copy2(sample_mp4, ws_up.resolve_upload_path("input.mp4"))

    adapter = LiveIngestorAdapter()
    ctx_up = BlockContext(
        job_id="job_upload_01",
        source_type="uploaded_media",
        source_uri="temp/jobs/job_upload_01/input.mp4",
        title="Uploaded Media",
        workspace=ws_up,
    )
    meta_up = adapter.run(ctx_up)
    assert isinstance(meta_up, MetaArtifact)
    assert meta_up.source_type == "uploaded_media"
    assert meta_up.ingest_mode == "audio_first"
    assert meta_up.source_width == 320
    assert meta_up.source_height == 180
    assert 10.0 <= meta_up.duration_sec <= 12.0
    assert ws_up.has_artifact("01_audio.mp3")

    ctx_missing = BlockContext(
        job_id="job_upload_01",
        source_type="uploaded_media",
        source_uri="uploads/missing.mp4",
        title="Missing",
        workspace=ws_up,
    )
    with pytest.raises(FileNotFoundError):
        adapter.run(ctx_missing)


def test_ingestor_resolves_uploaded_media_only_inside_uploads(tmp_path: Path) -> None:
    ws = JobWorkspace(tmp_path / "jobs", "job_01")
    ws.ensure_dirs()
    outside_file = tmp_path / "input.mp4"
    outside_file.touch()
    ws.resolve_artifact_path("input.mp4").touch()
    adapter = LiveIngestorAdapter()

    for uri, error in (
        (str(outside_file), InvalidArtifactPathError),
        ("temp/jobs/other_job/input.mp4", InvalidArtifactPathError),
        ("input.mp4", FileNotFoundError),
    ):
        ctx = BlockContext(
            job_id=ws.job_id, source_type="uploaded_media", source_uri=uri,
            title=None, workspace=ws,
        )
        with pytest.raises(error):
            adapter._resolve_uploaded_path(ctx)


def test_uploaded_mute_video_without_audio_stream_ingests_cleanly(tmp_path: Path) -> None:
    mute_mp4 = tmp_path / "mute_20s.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=320x180:d=15.0",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(mute_mp4),
        ],
        check=True,
        capture_output=True,
    )
    ws_mute = JobWorkspace(tmp_path / "jobs", "job_upload_mute")
    ws_mute.ensure_dirs()
    shutil.copy2(mute_mp4, ws_mute.resolve_upload_path("input.mp4"))

    adapter = LiveIngestorAdapter()
    ctx = BlockContext(
        job_id="job_upload_mute",
        source_type="uploaded_media",
        source_uri="temp/jobs/job_upload_mute/input.mp4",
        title="Silent 15s Clip",
        workspace=ws_mute,
    )
    meta = adapter.run(ctx)
    assert meta.audio_path is None
    assert meta.source_width == 320
    assert meta.source_height == 180
    assert 14.5 <= meta.duration_sec <= 15.5
    assert not ws_mute.has_artifact("01_audio.mp3")


def test_uploaded_audio_only_file_rejected_early(tmp_path: Path) -> None:
    audio_mp3 = tmp_path / "podcast_only.mp3"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", "sine=frequency=440:duration=12.0",
            "-c:a", "libmp3lame", "-b:a", "32k",
            str(audio_mp3),
        ],
        check=True,
        capture_output=True,
    )
    ws_aud = JobWorkspace(tmp_path / "jobs", "job_audio_only")
    ws_aud.ensure_dirs()
    shutil.copy2(audio_mp3, ws_aud.resolve_upload_path("input.mp3"))

    adapter = LiveIngestorAdapter()
    ctx = BlockContext(
        job_id="job_audio_only",
        source_type="uploaded_media",
        source_uri="temp/jobs/job_audio_only/input.mp3",
        title="Audio Only",
        workspace=ws_aud,
    )
    with pytest.raises(RuntimeError, match="AUDIO_ONLY_NOT_SUPPORTED"):
        adapter.run(ctx)


def test_probe_external_url_honors_bounded_probe_timeout_sec(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys
    import time
    from app.platform.config import Settings

    assert Settings().probe_timeout_sec == 25
    monkeypatch.setenv("PROBE_TIMEOUT_SEC", "12")
    assert Settings().probe_timeout_sec == 12

    # 1. Verify probe uses probe_timeout_sec rather than full ingestor timeout_sec
    seen_timeouts: list[int | None] = []
    seen_cmds: list[list[str]] = []

    def fake_cmd(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen_timeouts.append(kwargs.get("timeout"))  # type: ignore[arg-type]
        seen_cmds.append(list(cmd))
        return subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps({"title": "Quick", "duration": 60.0}), stderr=""
        )

    adapter_mock = LiveIngestorAdapter(
        timeout_sec=180,
        probe_timeout_sec=15,
        cmd_runner=fake_cmd,
        dns_resolver=_fake_public_dns,
    )
    info = adapter_mock.probe_external_url("https://example.com/watch?v=abc")
    assert info["title"] == "Quick"
    assert seen_timeouts == [15]
    assert "--force-ipv4" in seen_cmds[0]

    # 2. Verify a real hung subprocess fails within probe_timeout_sec budget
    hung_script = tmp_path / "hung_ytdlp.sh"
    hung_script.write_text(f"#!/bin/sh\nexec {sys.executable} -c 'import time; time.sleep(30)'\n")
    hung_script.chmod(0o755)

    adapter_hung = LiveIngestorAdapter(
        timeout_sec=180,
        probe_timeout_sec=1,
        ytdlp_bin=str(hung_script),
        dns_resolver=_fake_public_dns,
    )
    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="timed out after 1s"):
        adapter_hung.probe_external_url("https://example.com/watch?v=hung")
    elapsed = time.monotonic() - t0
    assert elapsed < 4.0


def test_cancellable_ingestor_terminates_sleeping_subprocess_within_5s(
    tmp_path: Path,
) -> None:
    import os
    import sys
    import threading
    import time
    from app.tools.clipper.blocks.ingestor import JobCancelledError

    pid_file = tmp_path / "child.pid"
    sleeper = tmp_path / "sleep_ytdlp.sh"
    sleeper.write_text(
        "#!/bin/sh\n"
        f"{sys.executable} -c 'import os, time; open(\"{pid_file}\", \"w\").write(str(os.getpid())); time.sleep(60)' &\n"
        "wait\n"
    )
    sleeper.chmod(0o755)

    cancelled = threading.Event()
    ws = JobWorkspace(tmp_path / "jobs", "job_cancel_sub")
    ws.ensure_dirs()
    ctx = BlockContext(
        job_id="job_cancel_sub",
        source_type="external_url",
        source_uri="https://example.com/watch?v=cancelme",
        title=None,
        workspace=ws,
        cancel_check=cancelled.is_set,
    )
    adapter = LiveIngestorAdapter(
        timeout_sec=60,
        probe_timeout_sec=60,
        ytdlp_bin=str(sleeper),
        dns_resolver=_fake_public_dns,
    )

    def _trigger_cancel() -> None:
        time.sleep(0.5)
        cancelled.set()

    t = threading.Thread(target=_trigger_cancel, daemon=True)
    t.start()

    t0 = time.monotonic()
    with pytest.raises(JobCancelledError, match="cancelled"):
        adapter.run(ctx)
    elapsed = time.monotonic() - t0
    t.join(timeout=2.0)

    assert elapsed < 5.0
    if pid_file.exists():
        child_pid = int(pid_file.read_text().strip())
        # Verify the child process in the process group was also terminated
        with pytest.raises(ProcessLookupError):
            os.kill(child_pid, 0)


def test_parse_json3_captions_handles_null_and_invalid_timestamps() -> None:
    # Null/non-numeric tStartMs events are skipped without aborting valid sibling cues;
    # null/non-numeric dDurationMs falls back safely to minimum cue duration.
    raw_json3 = {
        "events": [
            {"tStartMs": None, "dDurationMs": 2000, "segs": [{"utf8": "Skipped null start"}]},
            {"tStartMs": True, "dDurationMs": 2000, "segs": [{"utf8": "Skipped bool start"}]},
            {"tStartMs": "not-a-number", "dDurationMs": 2000, "segs": [{"utf8": "Skipped bad start"}]},
            {"tStartMs": float("nan"), "dDurationMs": 2000, "segs": [{"utf8": "Skipped nan start"}]},
            {"tStartMs": 1000, "dDurationMs": None, "segs": [{"utf8": "Valid cue null dur"}]},
            {"tStartMs": 3000, "dDurationMs": "bad", "segs": [{"utf8": "Valid cue bad dur"}, {"utf8": None}]},
        ]
    }
    artifact = parse_json3_captions(
        raw_json3, language="en", is_auto_generated=True, source_duration_sec=10.0
    )
    assert artifact is not None
    assert len(artifact.segments) == 2
    assert artifact.segments[0].text == "Valid cue null dur"
    assert artifact.segments[0].start == 1.0
    assert artifact.segments[0].end == 1.1
    assert artifact.segments[1].text == "Valid cue bad dur"
    assert artifact.segments[1].start == 3.0
    assert artifact.segments[1].end == 3.1

    # All events having null tStartMs returns None rather than raising
    all_null = {
        "events": [
            {"tStartMs": None, "dDurationMs": None, "segs": [{"utf8": "Only null start"}]},
        ]
    }
    assert (
        parse_json3_captions(
            all_null, language="en", is_auto_generated=False, source_duration_sec=10.0
        )
        is None
    )
    assert (
        parse_json3_captions(
            None, language="en", is_auto_generated=False, source_duration_sec=10.0  # type: ignore[arg-type]
        )
        is None
    )


def test_try_fetch_captions_degrades_gracefully_on_parse_error_during_ingest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = JobWorkspace(tmp_path, "job_cap_err")
    ws.ensure_dirs()
    fake_info = {
        "title": "Caption Parse Error Resilience",
        "duration": 25.0,
        "width": 1280,
        "height": 720,
        "language": "en",
        "subtitles": {"en": [{"ext": "json3", "url": "https://captions.example/bad.json3"}]},
    }

    def fake_cmd(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "--dump-single-json" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(fake_info), stderr="")
        if "-f" in cmd:
            out_tpl = cmd[cmd.index("-o") + 1]
            raw_wav = Path(out_tpl.replace("%(ext)s", "wav"))
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0", str(raw_wav)],
                check=True,
                capture_output=True,
            )
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.run(cmd, **kwargs)

    def boom_parse(*args: Any, **kwargs: Any) -> Any:
        raise TypeError("unexpected json3 structure")

    monkeypatch.setattr("app.tools.clipper.blocks.ingestor.parse_json3_captions", boom_parse)
    adapter = LiveIngestorAdapter(
        cmd_runner=fake_cmd,
        http_get=lambda url, timeout: json.dumps({"events": []}),
        dns_resolver=_fake_public_dns,
    )
    ctx = BlockContext(
        job_id="job_cap_err",
        source_type="external_url",
        source_uri="https://example.com/watch?v=cap_err",
        title=None,
        workspace=ws,
    )
    meta = adapter.run(ctx)
    assert meta.audio_path == "01_audio.mp3"
    assert meta.caption_path is None
    assert ws.has_artifact("01_audio.mp3")
    assert not ws.has_artifact("01_captions.json")


def test_download_external_audio_isolates_per_attempt_temp_dirs(tmp_path: Path) -> None:
    ws = JobWorkspace(tmp_path, "job_raw_iso")
    ws.ensure_dirs()

    # Pre-existing stale _raw_audio.* file in job_dir must be ignored
    stale_raw = ws.job_dir / "_raw_audio.wav"
    stale_raw.write_bytes(b"NOT_AN_AUDIO_FILE")

    seen_out_dirs: list[Path] = []

    def fake_cmd(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "-f" in cmd:
            out_tpl = cmd[cmd.index("-o") + 1]
            raw_path = Path(out_tpl.replace("%(ext)s", "wav"))
            seen_out_dirs.append(raw_path.parent)
            assert raw_path.parent != ws.job_dir
            assert raw_path.parent.parent == ws.job_dir
            assert raw_path.parent.name.startswith(".tmp_raw_audio_")
            if len(seen_out_dirs) == 1:
                # First attempt succeeds
                subprocess.run(
                    ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0", str(raw_path)],
                    check=True,
                    capture_output=True,
                )
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            # Second attempt writes a partial/empty-stream file and fails extraction
            raw_path.write_bytes(b"CORRUPT")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.run(cmd, **kwargs)

    adapter = LiveIngestorAdapter(cmd_runner=fake_cmd, dns_resolver=_fake_public_dns)
    ctx = BlockContext(
        job_id="job_raw_iso",
        source_type="external_url",
        source_uri="https://example.com/watch?v=iso",
        title=None,
        workspace=ws,
    )
    output_mp3 = ws.resolve_artifact_path("01_audio.mp3")

    assert adapter._download_external_audio(ctx, "https://example.com/watch?v=iso", output_mp3) is True
    assert output_mp3.is_file()
    assert stale_raw.exists()  # stale file untouched and ignored

    with pytest.raises(RuntimeError, match="ffmpeg audio extraction failed"):
        adapter._download_external_audio(ctx, "https://example.com/watch?v=iso", output_mp3)

    assert len(seen_out_dirs) == 2
    assert seen_out_dirs[0] != seen_out_dirs[1]
    assert not any(p.name.startswith(".tmp_raw_audio_") for p in ws.job_dir.iterdir())


def test_external_url_records_selected_audio_format_and_language_on_multi_dub_source(
    tmp_path: Path,
) -> None:
    ws = JobWorkspace(tmp_path, "job_ext_multidub")
    ws.ensure_dirs()

    fake_info = {
        "title": "Multi-Dub Japanese Talk",
        "duration": 600.0,
        "width": 1920,
        "height": 1080,
        "language": "ja",
        "formats": [
            {
                "format_id": "251-dub-en",
                "vcodec": "none",
                "acodec": "opus",
                "language": "en",
                "format_note": "English dubbed",
                "abr": 160,
            },
            {
                "format_id": "251-orig",
                "vcodec": "none",
                "acodec": "opus",
                "language": "ja-orig",
                "format_note": "Japanese original",
                "abr": 128,
            },
        ],
    }

    seen_audio_fmt_args: list[str] = []

    def fake_cmd(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "--dump-single-json" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(fake_info), stderr="")
        if "-f" in cmd:
            seen_audio_fmt_args.append(cmd[cmd.index("-f") + 1])
            out_tpl = cmd[cmd.index("-o") + 1]
            raw_wav = Path(out_tpl.replace("%(ext)s", "wav"))
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0", str(raw_wav)],
                check=True,
                capture_output=True,
            )
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.run(cmd, **kwargs)

    adapter = LiveIngestorAdapter(
        cmd_runner=fake_cmd,
        dns_resolver=_fake_public_dns,
    )
    ctx = BlockContext(
        job_id="job_ext_multidub",
        source_type="external_url",
        source_uri="https://www.youtube.com/watch?v=multidub123",
        title=None,
        workspace=ws,
    )
    meta = adapter.run(ctx)

    assert seen_audio_fmt_args == ["251-orig/bestaudio/best"]
    assert meta.selected_audio_format == "251-orig"
    assert meta.selected_audio_language == "ja"
    persisted = ws.read_json_artifact("01_meta.json", MetaArtifact)
    assert persisted.selected_audio_format == "251-orig"
    assert persisted.selected_audio_language == "ja"
