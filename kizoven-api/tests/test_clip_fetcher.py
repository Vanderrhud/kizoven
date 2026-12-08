"""Unit and integration tests for Live Block 4 (`clip_fetcher`): Frame-Accurate Slicing, Multi-Span Stitching, & 3-Tier Self-Healing."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.blocks.base import BlockContext
from app.blocks.clip_fetcher import LiveClipFetcherAdapter, compute_buffered_window
from app.blocks.stubs import StubClipFetcherAdapter
from app.config import Settings
from app.contracts.schemas import (
    ClipCandidate,
    ClipSpan,
    ClipsPlanArtifact,
    JobConfig,
    MetaArtifact,
    RawClipsArtifact,
    SkippedClipItem,
)
from app.contracts.workspace import InvalidArtifactPathError, JobWorkspace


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
    from app.contracts.schemas import ClipOverrides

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
