"""Unit and integration tests for Live Block 4 (`clip_fetcher`): Frame-Accurate Slicing, Multi-Span Stitching, & 3-Tier Self-Healing."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.tools.clipper.blocks.base import BlockContext
from app.tools.clipper.blocks.clip_fetcher import LiveClipFetcherAdapter, compute_buffered_window
from app.tools.clipper.blocks.stubs import StubClipFetcherAdapter
from app.platform.config import Settings
from app.tools.clipper.contracts.schemas import (
    ClipCandidate,
    ClipSpan,
    ClipsPlanArtifact,
    JobConfig,
    MetaArtifact,
    RawClipsArtifact,
    SkippedClipItem,
)
from app.platform.storage.workspace import InvalidArtifactPathError, JobWorkspace


def test_compute_buffered_window_frame_accurate_and_strict_eof() -> None:
    # Exact frame-accurate bounds: buffer == trim (no ±5s keyframe-shifting buffer)
    assert compute_buffered_window(
        trim_start_sec=2.0, trim_end_sec=35.0, duration_sec=120.0, buffer_sec=5.0
    ) == (2.0, 35.0, 2.0, 35.0)

    # Strict EOF guard: trim_end_sec exceeding duration_sec clamps to 120.0
    assert compute_buffered_window(
        trim_start_sec=100.0, trim_end_sec=121.0, duration_sec=120.0, buffer_sec=5.0
    ) == (100.0, 120.0, 100.0, 120.0)


def test_external_url_frame_accurate_download_selective_fetch_and_tier3_isolation(
    tmp_path: Path,
) -> None:
    ws = JobWorkspace(tmp_path, "job_fetch_yt")
    ws.ensure_dirs()
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_fetch_yt",
            source_type="external_url",
            source_uri="https://www.youtube.com/watch?v=demo123",
            title="YT Demo",
            duration_sec=300.0,
            ingest_mode="audio_first",
        ),
    )
    ws.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            clips=[
                ClipCandidate(
                    clip_id="clip_01",
                    title="Clip One",
                    hook="Hook One",
                    virality_score=92,
                    start=20.0,
                    end=65.0,
                    segment_ids=["S001", "S002"],
                ),
                ClipCandidate(
                    clip_id="clip_02",
                    title="Clip Two",
                    hook="Hook Two",
                    virality_score=85,
                    start=120.0,
                    end=165.0,
                    segment_ids=["S010", "S011"],
                ),
            ],
        ),
    )

    yt_cmds: list[list[str]] = []
    fail_clip_02 = {"enabled": False}

    def fake_cmd(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0].endswith("ffprobe"):
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    {
                        "format": {"duration": "45.0"},
                        "streams": [{"codec_type": "video"}, {"codec_type": "audio"}],
                    }
                ),
                stderr="",
            )
        if "-g" in cmd:
            # Simulate stream URL resolution unavailable so yt-dlp --download-sections fallback runs
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="no direct url")
        yt_cmds.append(cmd)
        assert "--download-sections" in cmd
        assert "--force-keyframes-at-cuts" in cmd
        out_idx = cmd.index("-o") + 1
        out_template = cmd[out_idx]
        if fail_clip_02["enabled"] and "clip_02" in out_template:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="broken stream")
        target = Path(out_template.replace("%(ext)s", "mp4"))
        target.write_bytes(b"FAKE_MP4_DATA")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    adapter = LiveClipFetcherAdapter(
        settings_provider=lambda: Settings(),
        cmd_runner=fake_cmd,
    )
    ctx = BlockContext(
        job_id="job_fetch_yt",
        source_type="external_url",
        source_uri="https://www.youtube.com/watch?v=demo123",
        title="YT Demo",
        workspace=ws,
    )
    out = adapter.run(ctx)
    assert isinstance(out, RawClipsArtifact)
    assert len(yt_cmds) == 2
    assert "*20.000-65.000" in yt_cmds[0]
    assert "*120.000-165.000" in yt_cmds[1]
    assert len(out.clips) == 2
    assert out.clips[0].buffer_start_sec == 20.0
    assert out.clips[0].trim_start_sec == 20.0

    # Tier 3 fault isolation: clip_02 fails all tiers while clip_01 succeeds
    fail_clip_02["enabled"] = True
    out_partial = adapter.run(ctx)
    assert [c.clip_id for c in out_partial.clips] == ["clip_01"]
    assert [s.clip_id for s in out_partial.skipped_clips] == ["clip_02"]

    # Review Mode selective fetch (only clip_01 selected)
    yt_cmds.clear()
    ctx_sel = BlockContext(
        job_id="job_fetch_yt",
        source_type="external_url",
        source_uri="https://www.youtube.com/watch?v=demo123",
        title="YT Demo",
        workspace=ws,
        job_config=JobConfig(selected_clip_ids=["clip_01"]),
    )
    out_sel = adapter.run(ctx_sel)
    assert len(out_sel.clips) == 1
    assert out_sel.clips[0].clip_id == "clip_01"


def test_uploaded_media_jump_cut_multi_span_and_tier2_audio_injection(
    tmp_path: Path,
) -> None:
    # 1. Create a 4s source video with video+audio for multi-span jump-cut stitching
    sample_mp4 = tmp_path / "source.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=320x180:d=4.0",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=4.0",
            "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
            str(sample_mp4),
        ],
        check=True,
        capture_output=True,
    )

    ws = JobWorkspace(tmp_path / "jobs", "job_fetch_jump")
    ws.ensure_dirs()
    shutil.copy2(sample_mp4, ws.resolve_upload_path("input.mp4"))
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_fetch_jump",
            source_type="uploaded_media",
            source_uri="temp/jobs/job_fetch_jump/input.mp4",
            title="Uploaded Jump Cut",
            duration_sec=4.0,
            ingest_mode="audio_first",
        ),
    )
    ws.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            clips=[
                ClipCandidate(
                    clip_id="clip_01",
                    title="Jump Cut Clip",
                    hook="Hook",
                    virality_score=90,
                    start=0.5,
                    end=3.5,
                    segment_ids=["S001", "S003"],
                    spans=[
                        ClipSpan(start=0.5, end=1.5, segment_ids=["S001"]),
                        ClipSpan(start=2.5, end=3.5, segment_ids=["S003"]),
                    ],
                )
            ],
        ),
    )

    adapter = LiveClipFetcherAdapter(settings_provider=lambda: Settings())
    ctx = BlockContext(
        job_id="job_fetch_jump",
        source_type="uploaded_media",
        source_uri="temp/jobs/job_fetch_jump/input.mp4",
        title="Uploaded Jump Cut",
        workspace=ws,
    )
    out = adapter.run(ctx)
    assert len(out.clips) == 1
    assert len(out.clips[0].spans) == 2
    raw_file = ws.resolve_artifact_path("clips_raw/clip_01.mp4")
    probe = adapter._probe_clip_streams(raw_file)
    assert probe["has_video"] is True
    assert probe["has_audio"] is True
    assert 1.5 <= probe["duration_sec"] <= 2.5

    # 2. Tier 2 Self-Healing: silent video (no audio stream) + 01_audio.mp3 -> audio injected!
    silent_mp4 = tmp_path / "silent_src.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=green:s=320x180:d=3.0",
            "-c:v", "libx264", "-preset", "ultrafast",
            str(silent_mp4),
        ],
        check=True,
        capture_output=True,
    )
    ws2 = JobWorkspace(tmp_path / "jobs", "job_fetch_tier2")
    ws2.ensure_dirs()
    shutil.copy2(silent_mp4, ws2.resolve_upload_path("input.mp4"))
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "sine=frequency=520:duration=3.0",
            "-c:a", "libmp3lame", "-b:a", "32k",
            str(ws2.resolve_artifact_path("01_audio.mp3")),
        ],
        check=True,
        capture_output=True,
    )
    ws2.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_fetch_tier2",
            source_type="uploaded_media",
            source_uri="temp/jobs/job_fetch_tier2/input.mp4",
            title="Silent Video",
            duration_sec=3.0,
            ingest_mode="audio_first",
            audio_path="01_audio.mp3",
        ),
    )
    ws2.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            clips=[
                ClipCandidate(
                    clip_id="clip_01",
                    title="Healed Clip",
                    hook="Hook",
                    virality_score=88,
                    start=0.5,
                    end=2.5,
                    segment_ids=["S001"],
                )
            ],
        ),
    )
    ctx2 = BlockContext(
        job_id="job_fetch_tier2",
        source_type="uploaded_media",
        source_uri="temp/jobs/job_fetch_tier2/input.mp4",
        title="Silent Video",
        workspace=ws2,
    )
    out2 = adapter.run(ctx2)
    assert len(out2.clips) == 1
    healed_probe = adapter._probe_clip_streams(
        ws2.resolve_artifact_path("clips_raw/clip_01.mp4")
    )
    assert healed_probe["has_video"] is True
    assert healed_probe["has_audio"] is True

    # 3. Genuinely mute uploaded video (`meta.audio_path=None`) validates cleanly with `has_audio=False`
    ws3 = JobWorkspace(tmp_path / "jobs", "job_fetch_mute")
    ws3.ensure_dirs()
    shutil.copy2(silent_mp4, ws3.resolve_upload_path("input.mp4"))
    ws3.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_fetch_mute",
            source_type="uploaded_media",
            source_uri="temp/jobs/job_fetch_mute/input.mp4",
            title="Mute Video",
            duration_sec=3.0,
            ingest_mode="audio_first",
            audio_path=None,
        ),
    )
    ws3.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            clips=[
                ClipCandidate(
                    clip_id="clip_01",
                    title="Mute Clip",
                    hook="Visual",
                    virality_score=85,
                    start=0.5,
                    end=2.5,
                    segment_ids=["S001"],
                )
            ],
        ),
    )
    ctx3 = BlockContext(
        job_id="job_fetch_mute",
        source_type="uploaded_media",
        source_uri="temp/jobs/job_fetch_mute/input.mp4",
        title="Mute Video",
        workspace=ws3,
    )
    out3 = adapter.run(ctx3)
    assert len(out3.clips) == 1
    mute_probe = adapter._probe_clip_streams(
        ws3.resolve_artifact_path("clips_raw/clip_01.mp4")
    )
    assert mute_probe["has_video"] is True
    assert mute_probe["has_audio"] is False


def test_clip_fetcher_resolves_uploaded_media_only_inside_uploads(tmp_path: Path) -> None:
    ws = JobWorkspace(tmp_path / "jobs", "job_01")
    ws.ensure_dirs()
    outside_file = tmp_path / "input.mp4"
    outside_file.touch()
    ws.resolve_artifact_path("input.mp4").touch()
    ctx = BlockContext(
        job_id=ws.job_id, source_type="uploaded_media", source_uri="uploads/input.mp4",
        title=None, workspace=ws,
    )
    adapter = LiveClipFetcherAdapter()

    for uri in (str(outside_file), "http://127.0.0.1/a.mp4", "temp/jobs/other_job/input.mp4"):
        with pytest.raises(InvalidArtifactPathError):
            adapter._resolve_media_input(ctx, uri)
    with pytest.raises(FileNotFoundError, match="Uploaded media source not found"):
        adapter._resolve_media_input(ctx, ctx.source_uri)


def test_external_url_resolves_stream_urls_once_and_uses_ultrafast_ffmpeg(
    tmp_path: Path,
) -> None:
    ws = JobWorkspace(tmp_path, "job_fetch_fast")
    ws.ensure_dirs()
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_fetch_fast",
            source_type="external_url",
            source_uri="https://www.youtube.com/watch?v=fast123",
            title="Fast Demo",
            duration_sec=300.0,
            ingest_mode="audio_first",
        ),
    )
    ws.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            clips=[
                ClipCandidate(
                    clip_id="clip_01",
                    title="One",
                    hook="H1",
                    virality_score=90,
                    start=10.0,
                    end=35.0,
                    segment_ids=["S001"],
                ),
                ClipCandidate(
                    clip_id="clip_02",
                    title="Two",
                    hook="H2",
                    virality_score=88,
                    start=80.0,
                    end=110.0,
                    segment_ids=["S002"],
                ),
            ],
        ),
    )

    resolve_calls = 0
    ffmpeg_cmds: list[list[str]] = []

    def fake_cmd(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        nonlocal resolve_calls
        if cmd[0].endswith("ffprobe"):
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    {
                        "format": {"duration": "25.0"},
                        "streams": [{"codec_type": "video"}, {"codec_type": "audio"}],
                    }
                ),
                stderr="",
            )
        if "-g" in cmd:
            resolve_calls += 1
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout="https://cdn.example/video.mp4\nhttps://cdn.example/audio.m4a\n",
                stderr="",
            )
        ffmpeg_cmds.append(cmd)
        target = Path(cmd[-1])
        target.write_bytes(b"FAST_SLICE_MP4")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    adapter = LiveClipFetcherAdapter(
        settings_provider=lambda: Settings(),
        cmd_runner=fake_cmd,
    )
    ctx = BlockContext(
        job_id="job_fetch_fast",
        source_type="external_url",
        source_uri="https://www.youtube.com/watch?v=fast123",
        title="Fast Demo",
        workspace=ws,
    )
    out = adapter.run(ctx)
    # Stream URL resolved strictly ONCE for 2 clips, sliced with ultrafast ffmpeg!
    assert resolve_calls == 1
    assert len(ffmpeg_cmds) == 2
    assert all("ultrafast" in cmd and "https://cdn.example/video.mp4" in cmd for cmd in ffmpeg_cmds)
    assert len(out.clips) == 2

    # Targeted single-clip trim re-fetch merges in place without removing clip_01
    from app.tools.clipper.contracts.schemas import ClipOverrides

    ctx_single = BlockContext(
        job_id="job_fetch_fast",
        source_type="external_url",
        source_uri="https://www.youtube.com/watch?v=fast123",
        title="Fast Demo",
        workspace=ws,
        target_clip_id="clip_02",
        clip_overrides=ClipOverrides(trim_start_sec=78.0, trim_end_sec=112.0),
    )
    merged = adapter.run(ctx_single)
    assert [c.clip_id for c in merged.clips] == ["clip_01", "clip_02"]
    assert merged.clips[0].trim_start_sec == 10.0
    assert merged.clips[1].trim_start_sec == 78.0
    assert merged.clips[1].trim_end_sec == 103.0 or merged.clips[1].trim_end_sec == 112.0


def _make_plan_clips(count: int) -> list[ClipCandidate]:
    return [
        ClipCandidate(
            clip_id=f"clip_{i:02d}",
            title=f"Clip {i}",
            hook=f"Hook {i}",
            virality_score=98 - i,
            start=float(i * 50),
            end=float(i * 50 + 35),
            segment_ids=[f"S{i:03d}"],
        )
        for i in range(1, count + 1)
    ]


@pytest.mark.parametrize("valid_slice", [False, True], ids=["invalid-slice", "valid-slice"])
def test_targeted_refetch_stages_until_validated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, valid_slice: bool
) -> None:
    ws = JobWorkspace(tmp_path, "job_refetch")
    ws.ensure_dirs()
    ctx = BlockContext(
        job_id=ws.job_id,
        source_type="uploaded_media",
        source_uri="uploads/input.mp4",
        title="Refetch",
        workspace=ws,
        target_clip_id="clip_01",
    )
    ws.resolve_upload_path("input.mp4").touch()
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id=ws.job_id, source_type=ctx.source_type, source_uri=ctx.source_uri,
            title="Refetch", duration_sec=200, ingest_mode="audio_first",
        ),
    )
    ws.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(provider="gemini", model="test", clips=_make_plan_clips(2)),
    )
    before = StubClipFetcherAdapter().run(ctx)
    before.skipped_clips = [
        SkippedClipItem(clip_id="clip_01", reason="Stale failure"),
        SkippedClipItem(clip_id="clip_03", reason="Unrelated failure"),
    ]
    manifest_path = ws.write_json_artifact("04_clips_raw.json", before)
    old_manifest = manifest_path.read_bytes()
    published = ws.resolve_artifact_path(before.clips[0].raw_path)
    other_clip = ws.resolve_artifact_path(before.clips[1].raw_path)
    published.write_bytes(b"old video")
    other_clip.write_bytes(b"other video")

    def slice_clip(*, target_mp4: Path, **kwargs: Any) -> None:
        assert target_mp4.parent.parent == ws.clips_raw_dir
        assert target_mp4.parent.name.startswith(".tmp_fetch_clip_01_")
        target_mp4.write_bytes(b"new video")

    def probe_clip(staged_mp4: Path) -> dict[str, Any]:
        assert staged_mp4.read_bytes() == b"new video"
        assert published.read_bytes() == b"old video"
        assert manifest_path.read_bytes() == old_manifest
        return {"has_video": valid_slice, "has_audio": False, "duration_sec": 20.0}

    adapter = LiveClipFetcherAdapter(settings_provider=Settings)
    monkeypatch.setattr(adapter, "_slice_uploaded_segment", slice_clip)
    monkeypatch.setattr(adapter, "_probe_clip_streams", probe_clip)
    if valid_slice:
        with published.open("rb") as previous_video:
            result = adapter.run(ctx)
            assert previous_video.read() == b"old video"
        assert published.read_bytes() == b"new video"
        assert result.clips[0].raw_path == before.clips[0].raw_path
        assert result.clips[0].trim_end_sec == 70.0
        assert result.clips[1:] == before.clips[1:]
        assert result.skipped_clips == before.skipped_clips[1:]
        assert ws.read_json_artifact("04_clips_raw.json", RawClipsArtifact) == result
    else:
        with pytest.raises(RuntimeError, match="Tier 1 repair failed"):
            adapter.run(ctx)
        assert published.read_bytes() == b"old video"
        assert manifest_path.read_bytes() == old_manifest

    assert other_clip.read_bytes() == b"other video"
    assert not list(ws.clips_raw_dir.glob(".tmp_fetch_*"))


def test_smart_source_cache_e2b_adaptive_height_and_out_of_workspace_cleanup(
    tmp_path: Path,
) -> None:
    ws = JobWorkspace(tmp_path, "job_smart_cache")
    ws.ensure_dirs()
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_smart_cache",
            source_type="youtube_url",
            source_uri="https://www.youtube.com/watch?v=long1h",
            title="1 Hour Video",
            duration_sec=3600.0,
            ingest_mode="audio_first",
        ),
    )
    ws.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            target_max_clips=4,
            clips=_make_plan_clips(6),  # 4 primary + 2 reserve
        ),
    )

    yt_dl_cmds: list[list[str]] = []
    ffmpeg_inputs: list[str] = []
    seen_cache_dirs: list[Path] = []

    def fake_cmd(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0].endswith("ffprobe"):
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    {
                        "format": {"duration": "35.0"},
                        "streams": [{"codec_type": "video"}, {"codec_type": "audio"}],
                    }
                ),
                stderr="",
            )
        if cmd[0].endswith("yt-dlp") or "yt-dlp" in Path(cmd[0]).name:
            yt_dl_cmds.append(cmd)
            out_idx = cmd.index("-o") + 1
            out_tpl = cmd[out_idx]
            target = Path(out_tpl.replace("%(ext)s", "mp4"))
            seen_cache_dirs.append(target.parent)
            target.write_bytes(b"FULL_720P_SOURCE")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[0] == "ffmpeg":
            in_idx = cmd.index("-i") + 1
            ffmpeg_inputs.append(cmd[in_idx])
            Path(cmd[-1]).write_bytes(b"LOCAL_SLICE")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected cmd: {cmd}")

    adapter = LiveClipFetcherAdapter(
        settings_provider=lambda: Settings(),
        cmd_runner=fake_cmd,
        disk_usage_fn=lambda _p: shutil._ntuple_diskusage(10 * 1024**3, 2 * 1024**3, 8 * 1024**3),
    )
    ctx = BlockContext(
        job_id="job_smart_cache",
        source_type="youtube_url",
        source_uri="https://www.youtube.com/watch?v=long1h",
        title="1 Hour Video",
        workspace=ws,
        job_config=JobConfig(output_resolution="720p", max_clips=4),
        allow_source_cache=True,
    )
    out = adapter.run(ctx)

    # Downloaded ONCE at <=720p outside ws.job_dir, sliced 4 primary clips locally (reserves skipped)
    assert len(yt_dl_cmds) == 1
    fmt_arg = yt_dl_cmds[0][yt_dl_cmds[0].index("-f") + 1]
    assert "height<=720" in fmt_arg
    assert len(ffmpeg_inputs) == 4
    assert all("source_full.mp4" in inp for inp in ffmpeg_inputs)
    assert [c.clip_id for c in out.clips] == ["clip_01", "clip_02", "clip_03", "clip_04"]
    assert seen_cache_dirs and not seen_cache_dirs[0].exists()
    assert not ws.resolve_artifact_path("source_full.mp4").exists()
    assert not any("source_full" in a for a in ws.list_artifacts())


def test_smart_source_cache_bypass_on_3_primary_low_disk_or_vps_opt_out(
    tmp_path: Path,
) -> None:
    ws = JobWorkspace(tmp_path, "job_cache_bypass")
    ws.ensure_dirs()
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_cache_bypass",
            source_type="external_url",
            source_uri="https://www.youtube.com/watch?v=bypass",
            title="Bypass Check",
            duration_sec=1800.0,
            ingest_mode="audio_first",
        ),
    )
    # 3 primary + 2 reserve = 5 total, but primary_count is 3 (<=3 -> must NOT trigger full download)
    ws.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            target_max_clips=3,
            clips=_make_plan_clips(5),
        ),
    )

    resolve_calls = 0

    def fake_cmd(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        nonlocal resolve_calls
        if cmd[0].endswith("ffprobe"):
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    {
                        "format": {"duration": "35.0"},
                        "streams": [{"codec_type": "video"}, {"codec_type": "audio"}],
                    }
                ),
                stderr="",
            )
        if "-g" in cmd:
            resolve_calls += 1
            return subprocess.CompletedProcess(
                cmd, 0, stdout="https://cdn.example/v.mp4\nhttps://cdn.example/a.m4a\n", stderr=""
            )
        assert "--download-sections" not in cmd
        Path(cmd[-1]).write_bytes(b"SLICE")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    adapter = LiveClipFetcherAdapter(
        settings_provider=lambda: Settings(),
        cmd_runner=fake_cmd,
        disk_usage_fn=lambda _p: shutil._ntuple_diskusage(10 * 1024**3, 2 * 1024**3, 8 * 1024**3),
    )
    ctx_three = BlockContext(
        job_id="job_cache_bypass",
        source_type="external_url",
        source_uri="https://www.youtube.com/watch?v=bypass",
        title="Bypass Check",
        workspace=ws,
        job_config=JobConfig(max_clips=3),
        allow_source_cache=True,
    )
    out = adapter.run(ctx_three)
    assert resolve_calls == 1
    assert len(out.clips) == 3

    # With 4 primary clips, low /tmp disk (< 2.5 GiB) or allow_source_cache=False also bypasses cache
    ws.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            target_max_clips=4,
            clips=_make_plan_clips(4),
        ),
    )
    adapter_low_disk = LiveClipFetcherAdapter(
        settings_provider=lambda: Settings(),
        cmd_runner=fake_cmd,
        disk_usage_fn=lambda _p: shutil._ntuple_diskusage(10 * 1024**3, 8 * 1024**3, 1 * 1024**3),
    )
    ctx_four = BlockContext(
        job_id="job_cache_bypass",
        source_type="external_url",
        source_uri="https://www.youtube.com/watch?v=bypass",
        title="Bypass Check",
        workspace=ws,
        job_config=JobConfig(max_clips=4),
        allow_source_cache=True,
    )
    assert adapter_low_disk._should_use_smart_source_cache(
        ctx=ctx_four,
        meta=ws.read_json_artifact("01_meta.json", MetaArtifact),
        primary_count=4,
    ) is False
    assert adapter._should_use_smart_source_cache(
        ctx=BlockContext(
            job_id="job_cache_bypass",
            source_type="external_url",
            source_uri="https://www.youtube.com/watch?v=bypass",
            title="Bypass Check",
            workspace=ws,
            allow_source_cache=False,
        ),
        meta=ws.read_json_artifact("01_meta.json", MetaArtifact),
        primary_count=4,
    ) is False


def test_smart_cache_failure_tier1_format_retry_and_reserve_pool_modes(
    tmp_path: Path,
) -> None:
    ws = JobWorkspace(tmp_path, "job_reserve_modes")
    ws.ensure_dirs()
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_reserve_modes",
            source_type="youtube_url",
            source_uri="https://www.youtube.com/watch?v=resmodes",
            title="Reserve Modes",
            duration_sec=1200.0,
            ingest_mode="audio_first",
        ),
    )
    # 4 primary + 2 reserve
    ws.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            target_max_clips=4,
            clips=_make_plan_clips(6),
        ),
    )

    section_formats_seen: list[str] = []

    def fake_cmd(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0].endswith("ffprobe"):
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    {
                        "format": {"duration": "35.0"},
                        "streams": [{"codec_type": "video"}, {"codec_type": "audio"}],
                    }
                ),
                stderr="",
            )
        if "-g" in cmd:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="stream unavailable")
        if "--download-sections" not in cmd:
            # Simulate Smart Source Cache full download failure -> fallback to per-clip section
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="cache download timeout")

        fmt = cmd[cmd.index("-f") + 1]
        out_tpl = cmd[cmd.index("-o") + 1]
        section_formats_seen.append(fmt)

        # clip_02 fails all tiers permanently
        if "clip_02" in out_tpl:
            return subprocess.CompletedProcess(
                cmd, 1, stdout="", stderr="ERROR: [youtube] demo: Requested format is not available"
            )
        # clip_03 hits "Requested format is not available" on first attempt, succeeds on adaptive retry
        if "clip_03" in out_tpl and "bestvideo[height<=" in fmt:
            return subprocess.CompletedProcess(
                cmd, 1, stdout="", stderr="ERROR: [youtube] demo: Requested format is not available"
            )

        target = Path(out_tpl.replace("%(ext)s", "mp4"))
        target.write_bytes(b"SECTION_MP4")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    adapter = LiveClipFetcherAdapter(
        settings_provider=lambda: Settings(),
        cmd_runner=fake_cmd,
        disk_usage_fn=lambda _p: shutil._ntuple_diskusage(10 * 1024**3, 2 * 1024**3, 8 * 1024**3),
    )

    # Auto Mode: cache fails -> falls back to per-clip, clip_03 recovers via bv*+ba retry,
    # clip_02 is skipped, and reserve clip_05 fills back to 4 clips (clip_06 untouched).
    auto_ctx = BlockContext(
        job_id="job_reserve_modes",
        source_type="youtube_url",
        source_uri="https://www.youtube.com/watch?v=resmodes",
        title="Reserve Modes",
        workspace=ws,
        job_config=JobConfig(max_clips=4),
        allow_source_cache=True,
    )
    out_auto = adapter.run(auto_ctx)
    assert [c.clip_id for c in out_auto.clips] == ["clip_01", "clip_03", "clip_04", "clip_05"]
    assert [s.clip_id for s in out_auto.skipped_clips] == ["clip_02"]
    assert any(f.startswith("bv*[height<=720]+ba") for f in section_formats_seen)

    # Review Mode: user explicitly chose clip_01 and clip_02 -> clip_02 fails, NO reserve substitution!
    review_ctx = BlockContext(
        job_id="job_reserve_modes",
        source_type="youtube_url",
        source_uri="https://www.youtube.com/watch?v=resmodes",
        title="Reserve Modes",
        workspace=ws,
        job_config=JobConfig(selected_clip_ids=["clip_01", "clip_02"]),
        allow_source_cache=False,
    )
    out_review = adapter.run(review_ctx)
    assert [c.clip_id for c in out_review.clips] == ["clip_01"]
    assert [s.clip_id for s in out_review.skipped_clips] == ["clip_02"]


@pytest.mark.parametrize("selected_ids", [["clip_missing"], []], ids=["unknown-id", "empty-list"])
def test_selected_clip_ids_matching_nothing_fails_without_fetching(
    tmp_path: Path, selected_ids: list[str]
) -> None:
    ws = JobWorkspace(tmp_path, "job_bad_selection")
    ws.ensure_dirs()
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_bad_selection",
            source_type="external_url",
            source_uri="https://www.youtube.com/watch?v=demo123",
            title="Bad Selection",
            duration_sec=300.0,
            ingest_mode="audio_first",
        ),
    )
    ws.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            clips=_make_plan_clips(2),
        ),
    )

    calls: list[list[str]] = []

    def fail_if_called(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        raise AssertionError(f"Unexpected command run for unmatched selection: {cmd}")

    adapter = LiveClipFetcherAdapter(
        settings_provider=lambda: Settings(),
        cmd_runner=fail_if_called,
    )
    ctx = BlockContext(
        job_id="job_bad_selection",
        source_type="external_url",
        source_uri="https://www.youtube.com/watch?v=demo123",
        title="Bad Selection",
        workspace=ws,
        job_config=JobConfig(selected_clip_ids=selected_ids),
    )
    with pytest.raises(RuntimeError, match="matched no clips"):
        adapter.run(ctx)

    assert calls == []
    assert not ws.has_artifact("04_clips_raw.json")


def test_multi_span_video_only_concat_heals_via_tier2_and_supports_mute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    silent_mp4 = tmp_path / "silent_multi.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=green:s=320x180:d=4.0",
            "-c:v", "libx264", "-preset", "ultrafast",
            str(silent_mp4),
        ],
        check=True,
        capture_output=True,
    )

    jump_plan = ClipsPlanArtifact(
        provider="gemini",
        model="gemini-flash-latest",
        clips=[
            ClipCandidate(
                clip_id="clip_01",
                title="Jump Silent",
                hook="Hook",
                virality_score=90,
                start=0.5,
                end=3.5,
                segment_ids=["S001", "S003"],
                spans=[
                    ClipSpan(start=0.5, end=1.5, segment_ids=["S001"]),
                    ClipSpan(start=2.5, end=3.5, segment_ids=["S003"]),
                ],
            )
        ],
    )
    adapter = LiveClipFetcherAdapter(settings_provider=lambda: Settings())

    # (a) Silent multi-span video + 01_audio.mp3 -> video-only concat + Tier 2 multi-span audio repair
    ws_heal = JobWorkspace(tmp_path / "jobs", "job_multi_tier2")
    ws_heal.ensure_dirs()
    shutil.copy2(silent_mp4, ws_heal.resolve_upload_path("input.mp4"))
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "sine=frequency=520:duration=4.0",
            "-c:a", "libmp3lame", "-b:a", "32k",
            str(ws_heal.resolve_artifact_path("01_audio.mp3")),
        ],
        check=True,
        capture_output=True,
    )
    ws_heal.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_multi_tier2",
            source_type="uploaded_media",
            source_uri="uploads/input.mp4",
            title="Silent Multi",
            duration_sec=4.0,
            ingest_mode="audio_first",
            audio_path="01_audio.mp3",
        ),
    )
    ws_heal.write_json_artifact("03_clips_plan.json", jump_plan)
    out_heal = adapter.run(
        BlockContext(
            job_id="job_multi_tier2",
            source_type="uploaded_media",
            source_uri="uploads/input.mp4",
            title="Silent Multi",
            workspace=ws_heal,
        )
    )
    assert len(out_heal.clips) == 1
    heal_probe = adapter._probe_clip_streams(ws_heal.resolve_artifact_path("clips_raw/clip_01.mp4"))
    assert heal_probe["has_video"] is True
    assert heal_probe["has_audio"] is True
    assert 1.5 <= heal_probe["duration_sec"] <= 2.5

    # (b) Genuinely mute multi-span video (audio_path=None) -> video-only concat succeeds cleanly
    ws_mute = JobWorkspace(tmp_path / "jobs", "job_multi_mute")
    ws_mute.ensure_dirs()
    shutil.copy2(silent_mp4, ws_mute.resolve_upload_path("input.mp4"))
    ws_mute.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_multi_mute",
            source_type="uploaded_media",
            source_uri="uploads/input.mp4",
            title="Mute Multi",
            duration_sec=4.0,
            ingest_mode="audio_first",
            audio_path=None,
        ),
    )
    ws_mute.write_json_artifact("03_clips_plan.json", jump_plan)
    out_mute = adapter.run(
        BlockContext(
            job_id="job_multi_mute",
            source_type="uploaded_media",
            source_uri="uploads/input.mp4",
            title="Mute Multi",
            workspace=ws_mute,
        )
    )
    assert len(out_mute.clips) == 1
    mute_probe = adapter._probe_clip_streams(ws_mute.resolve_artifact_path("clips_raw/clip_01.mp4"))
    assert mute_probe["has_video"] is True
    assert mute_probe["has_audio"] is False
    assert 1.5 <= mute_probe["duration_sec"] <= 2.5

    # (c) Mixed-audio multi-span (part 0 has audio, part 1 video-only) + 01_audio.mp3 -> falls back to video-only concat + Tier 2
    av_mp4 = tmp_path / "av_multi.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=320x180:d=4.0",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=4.0",
            "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
            str(av_mp4),
        ],
        check=True,
        capture_output=True,
    )
    ws_mixed = JobWorkspace(tmp_path / "jobs", "job_multi_mixed")
    ws_mixed.ensure_dirs()
    shutil.copy2(silent_mp4, ws_mixed.resolve_upload_path("input.mp4"))
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "sine=frequency=520:duration=4.0",
            "-c:a", "libmp3lame", "-b:a", "32k",
            str(ws_mixed.resolve_artifact_path("01_audio.mp3")),
        ],
        check=True,
        capture_output=True,
    )
    ws_mixed.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_multi_mixed",
            source_type="uploaded_media",
            source_uri="uploads/input.mp4",
            title="Mixed Multi",
            duration_sec=4.0,
            ingest_mode="audio_first",
            audio_path="01_audio.mp3",
        ),
    )
    ws_mixed.write_json_artifact("03_clips_plan.json", jump_plan)
    mixed_adapter = LiveClipFetcherAdapter(settings_provider=lambda: Settings())
    orig_slice = mixed_adapter._slice_uploaded_segment

    def mixed_slice(*, start_sec: float, target_mp4: Path, **kwargs: Any) -> None:
        src = str(av_mp4) if start_sec < 1.0 else str(silent_mp4)
        kwargs_fixed = {**kwargs, "source_input": src}
        orig_slice(start_sec=start_sec, target_mp4=target_mp4, **kwargs_fixed)

    monkeypatch.setattr(mixed_adapter, "_slice_uploaded_segment", mixed_slice)
    out_mixed = mixed_adapter.run(
        BlockContext(
            job_id="job_multi_mixed",
            source_type="uploaded_media",
            source_uri="uploads/input.mp4",
            title="Mixed Multi",
            workspace=ws_mixed,
        )
    )
    assert len(out_mixed.clips) == 1
    mixed_probe = mixed_adapter._probe_clip_streams(
        ws_mixed.resolve_artifact_path("clips_raw/clip_01.mp4")
    )
    assert mixed_probe["has_video"] is True
    assert mixed_probe["has_audio"] is True
    assert 1.5 <= mixed_probe["duration_sec"] <= 2.5


def test_multi_span_validates_per_part_physical_duration_and_triggers_recovery_or_skip(
    tmp_path: Path,
) -> None:
    ws = JobWorkspace(tmp_path, "job_part_dur")
    ws.ensure_dirs()
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_part_dur",
            source_type="external_url",
            source_uri="https://www.youtube.com/watch?v=partdur",
            title="Part Duration Check",
            duration_sec=300.0,
            ingest_mode="audio_first",
        ),
    )
    ws.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            target_max_clips=2,
            clips=[
                ClipCandidate(
                    clip_id="clip_01",
                    title="Recoverable Jump",
                    hook="H1",
                    virality_score=95,
                    start=10.0,
                    end=40.0,
                    segment_ids=["S001", "S002"],
                    spans=[
                        ClipSpan(start=10.0, end=20.0, segment_ids=["S001"]),
                        ClipSpan(start=30.0, end=40.0, segment_ids=["S002"]),
                    ],
                ),
                ClipCandidate(
                    clip_id="clip_02",
                    title="Broken Jump",
                    hook="H2",
                    virality_score=90,
                    start=50.0,
                    end=80.0,
                    segment_ids=["S003", "S004"],
                    spans=[
                        ClipSpan(start=50.0, end=60.0, segment_ids=["S003"]),
                        ClipSpan(start=70.0, end=80.0, segment_ids=["S004"]),
                    ],
                ),
                ClipCandidate(
                    clip_id="clip_03",
                    title="Reserve Clip",
                    hook="H3",
                    virality_score=85,
                    start=100.0,
                    end=115.0,
                    segment_ids=["S005"],
                ),
            ],
        ),
    )

    concat_calls: list[list[str]] = []
    part_durations: dict[str, tuple[bool, float]] = {}

    def fake_cmd(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0].endswith("ffprobe"):
            p = Path(cmd[-1])
            has_vid, dur = part_durations.get(p.name, (True, 20.0))
            streams = [{"codec_type": "video"}, {"codec_type": "audio"}] if has_vid else [{"codec_type": "audio"}]
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps({"format": {"duration": str(dur)}, "streams": streams}),
                stderr="",
            )
        if "-g" in cmd:
            return subprocess.CompletedProcess(
                cmd, 0, stdout="https://cdn.example/v.mp4\nhttps://cdn.example/a.m4a\n", stderr=""
            )
        if cmd[0] == "ffmpeg" and "-filter_complex" in cmd:
            concat_calls.append(cmd)
            out_path = Path(cmd[-1])
            part_durations[out_path.name] = (True, 20.0)
            out_path.write_bytes(b"STITCHED")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[0] == "ffmpeg":
            out_path = Path(cmd[-1])
            # clip_01 attempt 1 (remote stream slice): truncated part 1 (3.0s for 10.0s span)
            if "clip_01_span_1" in out_path.name:
                part_durations[out_path.name] = (True, 3.0)
            elif "clip_01_span_0" in out_path.name:
                part_durations[out_path.name] = (True, 10.0)
            # clip_02 attempt 1: overlong part 0 (15.0s for 10.0s span)
            elif "clip_02_span_0" in out_path.name:
                part_durations[out_path.name] = (True, 15.0)
            elif "clip_02_span_1" in out_path.name:
                part_durations[out_path.name] = (True, 10.0)
            elif "clip_03" in out_path.name:
                part_durations[out_path.name] = (True, 15.0)
            out_path.write_bytes(b"PART")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if "yt-dlp" in Path(cmd[0]).name:
            out_tpl = cmd[cmd.index("-o") + 1]
            target = Path(out_tpl.replace("%(ext)s", "mp4"))
            # clip_01 Tier 1 fallback recovers to accurate 10.0s per part
            if "clip_01_span_" in target.name:
                part_durations[target.name] = (True, 10.0)
            # clip_02 Tier 1 fallback has missing video stream on part 1
            elif "clip_02_span_0" in target.name:
                part_durations[target.name] = (True, 10.0)
            elif "clip_02_span_1" in target.name:
                part_durations[target.name] = (False, 10.0)
            target.write_bytes(b"YTDLP_PART")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected cmd: {cmd}")

    adapter = LiveClipFetcherAdapter(
        settings_provider=lambda: Settings(),
        cmd_runner=fake_cmd,
    )
    ctx = BlockContext(
        job_id="job_part_dur",
        source_type="external_url",
        source_uri="https://www.youtube.com/watch?v=partdur",
        title="Part Duration Check",
        workspace=ws,
        job_config=JobConfig(max_clips=2),
        allow_source_cache=False,
    )
    out = adapter.run(ctx)

    # clip_01 recovered on Tier 1, clip_02 skipped (neither attempt ran ffmpeg concat), reserve clip_03 used
    assert [c.clip_id for c in out.clips] == ["clip_01", "clip_03"]
    assert len(out.skipped_clips) == 1
    assert out.skipped_clips[0].clip_id == "clip_02"
    assert "clip_02_span_1" in out.skipped_clips[0].reason
    assert len(concat_calls) == 1
    assert any("clip_01" in arg for arg in concat_calls[0])


def test_clip_fetcher_audio_lock_override_1080p_honesty_dimensions_and_inward_trim(
    tmp_path: Path,
) -> None:
    from app.tools.clipper.contracts.schemas import ClipOverrides

    ws = JobWorkspace(tmp_path, "job_fetch_lock_1080")
    ws.ensure_dirs()
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_fetch_lock_1080",
            source_type="youtube_url",
            source_uri="https://www.youtube.com/watch?v=lock1080",
            title="1080p Original Audio",
            duration_sec=1800.0,
            ingest_mode="audio_first",
            audio_path="01_audio.mp3",
            selected_audio_format="251-orig",
            selected_audio_language="ja",
            source_width=1920,
            source_height=1080,
        ),
    )
    ws.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            target_max_clips=4,
            clips=_make_plan_clips(4),
        ),
    )

    yt_formats_seen: list[str] = []

    def fake_cmd(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0].endswith("ffprobe"):
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    {
                        "format": {"duration": "35.0"},
                        "streams": [
                            {"codec_type": "video", "width": 1280, "height": 720},
                            {"codec_type": "audio"},
                        ],
                    }
                ),
                stderr="",
            )
        if "yt-dlp" in Path(cmd[0]).name:
            fmt = cmd[cmd.index("-f") + 1]
            yt_formats_seen.append(fmt)
            if "-g" in cmd:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="force section fallback")
            out_tpl = cmd[cmd.index("-o") + 1]
            target = Path(out_tpl.replace("%(ext)s", "mp4"))
            target.write_bytes(b"LOCKED_MP4")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[0] == "ffmpeg":
            Path(cmd[-1]).write_bytes(b"SLICED_MP4")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected cmd: {cmd}")

    adapter = LiveClipFetcherAdapter(
        settings_provider=lambda: Settings(),
        cmd_runner=fake_cmd,
        disk_usage_fn=lambda _p: shutil._ntuple_diskusage(10 * 1024**3, 2 * 1024**3, 8 * 1024**3),
    )

    # 1. Smart Source Cache carries selected_audio_format and populates video_width/video_height
    ctx_cache = BlockContext(
        job_id="job_fetch_lock_1080",
        source_type="youtube_url",
        source_uri="https://www.youtube.com/watch?v=lock1080",
        title="1080p Original Audio",
        workspace=ws,
        job_config=JobConfig(output_resolution="720p", max_clips=4),
        allow_source_cache=True,
    )
    out = adapter.run(ctx_cache)
    assert yt_formats_seen
    assert yt_formats_seen[0].startswith(
        "bestvideo[height<=720][vcodec^=avc1]+251-orig/bestvideo[height<=720]+251-orig/"
    )
    assert out.clips[0].video_width == 1280
    assert out.clips[0].video_height == 720

    # 2. Inward trim on clip_01 (50..85 -> 55..75) reuses existing buffered raw clip WITHOUT refetching!
    yt_formats_seen.clear()
    ctx_inward = BlockContext(
        job_id="job_fetch_lock_1080",
        source_type="youtube_url",
        source_uri="https://www.youtube.com/watch?v=lock1080",
        title="1080p Original Audio",
        workspace=ws,
        job_config=JobConfig(output_resolution="720p", max_clips=4),
        target_clip_id="clip_01",
        clip_overrides=ClipOverrides(trim_start_sec=55.0, trim_end_sec=75.0),
    )
    out_inward = adapter.run(ctx_inward)
    assert yt_formats_seen == []
    c1 = next(c for c in out_inward.clips if c.clip_id == "clip_01")
    assert c1.buffer_start_sec == 50.0
    assert c1.buffer_end_sec == 85.0
    assert c1.trim_start_sec == 55.0
    assert c1.trim_end_sec == 75.0
    assert c1.video_width == 1280 and c1.video_height == 720

    # 3. Single-clip override output_resolution="1080p" overrides job_config="720p" in yt-dlp selector
    #    (and carries selected_audio_format into both -g and --download-sections!)
    yt_formats_seen.clear()
    ctx_1080_override = BlockContext(
        job_id="job_fetch_lock_1080",
        source_type="youtube_url",
        source_uri="https://www.youtube.com/watch?v=lock1080",
        title="1080p Original Audio",
        workspace=ws,
        job_config=JobConfig(output_resolution="720p", max_clips=4),
        target_clip_id="clip_01",
        clip_overrides=ClipOverrides(output_resolution="1080p", trim_start_sec=55.0, trim_end_sec=75.0),
    )
    adapter.run(ctx_1080_override)
    assert len(yt_formats_seen) >= 2
    assert all(
        f.startswith("bestvideo[height<=1080][vcodec^=avc1]+251-orig/bestvideo[height<=1080]+251-orig/")
        for f in yt_formats_seen
    )

    # 4. Unsafe injected selected_audio_format is ignored safely
    ws_unsafe = JobWorkspace(tmp_path, "job_fetch_unsafe_fmt")
    ws_unsafe.ensure_dirs()
    ws_unsafe.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_fetch_unsafe_fmt",
            source_type="youtube_url",
            source_uri="https://www.youtube.com/watch?v=unsafe1",
            title="Unsafe Format Guard",
            duration_sec=300.0,
            ingest_mode="audio_first",
            selected_audio_format="251+bad/inject",
        ),
    )
    ws_unsafe.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(provider="gemini", model="test", clips=_make_plan_clips(1)),
    )
    yt_formats_seen.clear()
    adapter.run(
        BlockContext(
            job_id="job_fetch_unsafe_fmt",
            source_type="youtube_url",
            source_uri="https://www.youtube.com/watch?v=unsafe1",
            title="Unsafe Format Guard",
            workspace=ws_unsafe,
        )
    )
    assert yt_formats_seen and all("inject" not in f for f in yt_formats_seen)

    # 5. Honest 1080p guard rejects source_height < 1080 (both via job_config and clip_overrides)
    ws_720 = JobWorkspace(tmp_path, "job_fetch_720_only")
    ws_720.ensure_dirs()
    ws_720.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_fetch_720_only",
            source_type="youtube_url",
            source_uri="https://www.youtube.com/watch?v=only720",
            title="720p Source",
            duration_sec=300.0,
            ingest_mode="audio_first",
            source_width=1280,
            source_height=720,
        ),
    )
    ws_720.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(provider="gemini", model="test", clips=_make_plan_clips(1)),
    )
    with pytest.raises(ValueError, match="Source video resolution does not support honest 1080p export"):
        adapter.run(
            BlockContext(
                job_id="job_fetch_720_only",
                source_type="youtube_url",
                source_uri="https://www.youtube.com/watch?v=only720",
                title="720p Source",
                workspace=ws_720,
                job_config=JobConfig(output_resolution="1080p"),
            )
        )
    with pytest.raises(ValueError, match="Source video resolution does not support honest 1080p export"):
        adapter.run(
            BlockContext(
                job_id="job_fetch_720_only",
                source_type="youtube_url",
                source_uri="https://www.youtube.com/watch?v=only720",
                title="720p Source",
                workspace=ws_720,
                job_config=JobConfig(output_resolution="720p"),
                target_clip_id="clip_01",
                clip_overrides=ClipOverrides(output_resolution="1080p"),
            )
        )
