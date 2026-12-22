"""Unit and integration tests for Live Block 6 (`renderer`): `map_global_to_clip_time`, Space-Anchored `{\\k}`, Line Breakers, & `-af loudnorm -ar 44100`."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.tools.clipper.blocks.base import BlockContext
from app.tools.clipper.blocks.renderer import (
    LiveRendererAdapter,
    build_ffmpeg_filtergraph,
    format_ass_timestamp,
    generate_ass_subtitles,
    has_ass_dialogue_events,
    sanitize_subtitle_word,
)
from app.platform.config import Settings
from app.tools.clipper.contracts.schemas import (
    ClipCropPlan,
    ClipOverrides,
    SubtitleStyleOverrides,
    ClipSpan,
    CropPlanArtifact,
    CropRegion,
    CropShot,
    JobConfig,
    RawClipItem,
    RawClipsArtifact,
    RenderManifestArtifact,
    RenderedClipItem,
    TranscriptArtifact,
    TranscriptSegment,
    WordTimestamp,
    map_global_to_clip_time,
)
from app.platform.storage.workspace import JobWorkspace


def test_map_global_to_clip_time_jump_cuts_and_noise_sanitization() -> None:
    spans = [
        ClipSpan(start=10.0, end=20.0, segment_ids=["S001"]),
        ClipSpan(start=35.0, end=50.0, segment_ids=["S003"]),
    ]
    assert map_global_to_clip_time(10.0, spans) == 0.0
    assert map_global_to_clip_time(15.5, spans) == 5.5
    # Skipped jump-cut gap (20.0..35.0) returns None
    assert map_global_to_clip_time(25.0, spans) is None
    # Second span starts at clip-local 10.0s
    assert map_global_to_clip_time(35.0, spans) == 10.0
    assert map_global_to_clip_time(42.5, spans) == 17.5

    assert sanitize_subtitle_word("[AUDIENCE]") == ""
    assert sanitize_subtitle_word("(Laughter)") == ""
    assert sanitize_subtitle_word("♪") == ""
    assert sanitize_subtitle_word("Hello♪") == "Hello"


def test_generate_ass_subtitles_space_anchored_pauses_line_breakers_and_fit_blur_margin() -> None:
    assert format_ass_timestamp(65.25) == "0:01:05.25"

    # Multi-span jump-cut clip: [20..25] and [40..46] (skipping 25..40)
    spans = [
        ClipSpan(start=20.0, end=25.0, segment_ids=["S001"]),
        ClipSpan(start=40.0, end=46.0, segment_ids=["S003"]),
    ]
    tx = TranscriptArtifact(
        provider="deepgram",
        language="en",
        stage="word_precise",
        segments=[
            TranscriptSegment(
                id="S001",
                start=20.0,
                end=25.0,
                speaker="speaker_0",
                text="[MUSIC] Hello world, ♪ wait",
                words=[
                    WordTimestamp(word="[MUSIC]", start=20.0, end=20.3, speaker="speaker_0"),
                    WordTimestamp(word="Hello", start=20.5, end=21.0, speaker="speaker_0"),
                    # 0.30s (30cs) intra-line pause before 'world,' -> must emit {\k30} 
                    WordTimestamp(word="world,", start=21.3, end=21.8, speaker="speaker_0"),
                    WordTimestamp(word="♪", start=21.85, end=21.95, speaker="speaker_0"),
                    # Clause break after 'world,' (>= 2 words) puts 'wait' on next line!
                    WordTimestamp(word="wait", start=22.0, end=22.5, speaker="speaker_0"),
                    # Speaker change to speaker_1 must break to a new line immediately!
                    WordTimestamp(word="yes!", start=22.6, end=23.0, speaker="speaker_1"),
                ],
            ),
            TranscriptSegment(
                id="S002",
                start=28.0,
                end=32.0,
                speaker="speaker_0",
                text="Skipped filler words",
                words=[
                    WordTimestamp(word="Skipped", start=28.0, end=29.0, speaker="speaker_0"),
                ],
            ),
            TranscriptSegment(
                id="S003",
                start=40.0,
                end=46.0,
                speaker="speaker_1",
                text="Supercalifragilistic awesome",
                words=[
                    WordTimestamp(word="Supercalifragilistic", start=40.5, end=41.2, speaker="speaker_1"),
                    # Projected > 24 chars forces new line
                    WordTimestamp(word="awesome", start=41.3, end=42.0, speaker="speaker_1"),
                ],
            ),
        ],
    )

    ass = generate_ass_subtitles(
        tx,
        trim_start_sec=20.0,
        trim_end_sec=46.0,
        spans=spans,
        layout="fit_blur",
        play_res_x=720,
        play_res_y=1280,
        words_per_caption=4,
        subtitle_preset="boxed_highlight",
    )
    assert "[MUSIC]" not in ass
    assert "♪" not in ass
    assert "Skipped" not in ass
    # Adaptive margin_v for fit_blur (~24% of 1280 = 307)
    assert ",307,1" in ass

    dialogues = [line for line in ass.splitlines() if line.startswith("Dialogue: ")]
    # Line 1: Hello + {\k30}  + world, (clause break)
    assert r"{\kf50}Hello{\k30} {\kf50}world," in dialogues[0]
    # Line 2: wait (speaker_0) separated from Line 3: yes! (speaker_1)
    assert "wait" in dialogues[1] and "yes!" not in dialogues[1]
    assert "yes!" in dialogues[2]
    # Line 4 & 5: char-limit break (~24 chars) at clip-local 5.5s (40.5 -> 5.0 + 0.5)
    assert "0:00:05.50" in dialogues[3]
    assert "Supercalifragilistic" in dialogues[3] and "awesome" not in dialogues[3]
    assert "awesome" in dialogues[4]

    ass_none = generate_ass_subtitles(
        tx, trim_start_sec=20.0, trim_end_sec=46.0, subtitle_preset="none"
    )
    assert not has_ass_dialogue_events(ass_none)


def test_build_ffmpeg_filtergraph_clip_local_multishot_and_fit_blur() -> None:
    multi_plan = ClipCropPlan(
        clip_id="clip_01",
        source_width=1920,
        source_height=1080,
        shots=[
            CropShot(
                start=0.0,
                end=2.0,
                layout="single_face",
                regions=[CropRegion(x=0.1, y=0.0, width=0.3164, height=1.0)],
            ),
            CropShot(
                start=2.0,
                end=5.0,
                layout="single_face",
                regions=[CropRegion(x=0.5, y=0.0, width=0.3164, height=1.0)],
            ),
        ],
    )
    fg, is_complex = build_ffmpeg_filtergraph(
        multi_plan,
        out_w=720,
        out_h=1280,
        ass_rel_path="output/clip_01.ass",
        trim_start_sec=10.0,
        trim_end_sec=15.0,
        clip_dur_sec=5.0,
    )
    assert is_complex is True
    assert "split=2[v0][v1]" in fg
    assert "trim=start=0.000:end=2.000" in fg
    assert "trim=start=2.000:end=5.000" in fg
    assert "concat=n=2:v=1:a=0,ass=output/clip_01.ass[vout]" in fg


def test_live_renderer_renders_with_loudnorm_44100_and_silent_clip_safety(
    tmp_path: Path,
) -> None:
    ws = JobWorkspace(tmp_path / "jobs", "job_ren_01")
    ws.ensure_dirs()

    raw_01 = ws.resolve_artifact_path("clips_raw/clip_01.mp4")
    raw_02 = ws.resolve_artifact_path("clips_raw/clip_02.mp4")

    # clip_01 has video + audio (48kHz sine -> should be normalized with loudnorm and -ar 44100)
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=navy:s=640x360:d=2.0",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.0",
            "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
            str(raw_01),
        ],
        check=True,
        capture_output=True,
    )
    # clip_02 is video-only (no audio stream) -> must render cleanly without loudnorm failure
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=maroon:s=640x360:d=2.0",
            "-c:v", "libx264", "-preset", "ultrafast",
            str(raw_02),
        ],
        check=True,
        capture_output=True,
    )

    ws.write_json_artifact(
        "02_transcript.json",
        TranscriptArtifact(
            provider="deepgram",
            language="id",
            stage="word_precise",
            segments=[
                TranscriptSegment(
                    id="S001",
                    start=10.5,
                    end=12.0,
                    text="Tes render vertikal",
                    words=[
                        WordTimestamp(word="Tes", start=10.5, end=11.0),
                        WordTimestamp(word="render", start=11.0, end=11.5),
                        WordTimestamp(word="vertikal", start=11.5, end=12.0),
                    ],
                )
            ],
        ),
    )
    ws.write_json_artifact(
        "04_clips_raw.json",
        RawClipsArtifact(
            fetcher_adapter="ytdlp_ffmpeg_clip_fetcher",
            clips=[
                RawClipItem(
                    clip_id="clip_01",
                    raw_path="clips_raw/clip_01.mp4",
                    buffer_start_sec=10.0,
                    buffer_end_sec=12.0,
                    trim_start_sec=10.0,
                    trim_end_sec=12.0,
                    spans=[ClipSpan(start=10.0, end=12.0, segment_ids=["S001"])],
                ),
                RawClipItem(
                    clip_id="clip_02",
                    raw_path="clips_raw/clip_02.mp4",
                    buffer_start_sec=10.0,
                    buffer_end_sec=12.0,
                    trim_start_sec=10.0,
                    trim_end_sec=12.0,
                    spans=[ClipSpan(start=10.0, end=12.0, segment_ids=["S001"])],
                ),
            ],
        ),
    )
    ws.write_json_artifact(
        "04_crop_plan.json",
        CropPlanArtifact(
            reframer_adapter="scene_face_reframer",
            plans=[
                ClipCropPlan(
                    clip_id="clip_01",
                    source_width=640,
                    source_height=360,
                    shots=[
                        CropShot(
                            start=0.0,
                            end=1.0,
                            layout="single_face",
                            regions=[CropRegion(x=0.1, y=0.0, width=0.3164, height=1.0)],
                        ),
                        CropShot(
                            start=1.0,
                            end=2.0,
                            layout="single_face",
                            regions=[CropRegion(x=0.45, y=0.0, width=0.3164, height=1.0)],
                        ),
                    ],
                ),
                ClipCropPlan(
                    clip_id="clip_02",
                    source_width=640,
                    source_height=360,
                    shots=[
                        CropShot(
                            start=0.0,
                            end=2.0,
                            layout="fit_blur",
                            regions=[CropRegion(x=0.0, y=0.0, width=1.0, height=1.0)],
                        )
                    ],
                ),
            ],
        ),
    )

    adapter = LiveRendererAdapter(
        settings_provider=lambda: Settings(
            renderer_output_width=360,
            renderer_output_height=640,
            renderer_preset="ultrafast",
            renderer_threads=2,
        )
    )
    ctx = BlockContext(
        job_id="job_ren_01",
        source_type="uploaded_media",
        source_uri="temp/jobs/job_ren_01/input.mp4",
        title="Render Test",
        workspace=ws,
        job_config=JobConfig(subtitle_preset="clean_karaoke"),
    )
    manifest = adapter.run(ctx)

    assert isinstance(manifest, RenderManifestArtifact)
    assert len(manifest.outputs) == 2
    assert manifest.outputs[0].poster_path == "output/clip_01.jpg"
    assert manifest.outputs[1].poster_path == "output/clip_02.jpg"

    poster_01 = ws.resolve_artifact_path("output/clip_01.jpg")
    poster_02 = ws.resolve_artifact_path("output/clip_02.jpg")
    assert poster_01.is_file() and poster_01.read_bytes().startswith(b"\xff\xd8")
    assert poster_02.is_file() and poster_02.read_bytes().startswith(b"\xff\xd8")
    poster_probe = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "stream=width,height",
            "-of", "json",
            str(poster_01),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    p_stream = json.loads(poster_probe.stdout)["streams"][0]
    assert p_stream["width"] == 360 and p_stream["height"] == 640

    # Verify clip_01 has 360x640 h264 video AND 44100 Hz normalized AAC audio
    out_01 = ws.resolve_artifact_path("output/clip_01.mp4")
    probe = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "stream=codec_type,codec_name,width,height,sample_rate",
            "-of", "json",
            str(out_01),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    streams = json.loads(probe.stdout)["streams"]
    v_stream = next(s for s in streams if s["codec_type"] == "video")
    a_stream = next(s for s in streams if s["codec_type"] == "audio")
    assert v_stream["width"] == 360 and v_stream["height"] == 640
    assert v_stream["codec_name"] == "h264"
    assert str(a_stream["sample_rate"]) == "44100"

    # Targeted single-clip re-render applies word_edits (timestamp-anchored) and merges in place
    from app.tools.clipper.contracts.schemas import WordEdit, ClipOverrides

    t_data = ws.read_json_artifact("02_transcript.json", TranscriptArtifact)
    w0 = t_data.segments[0].words[0]
    w1 = t_data.segments[0].words[1]
    ctx_polish = BlockContext(
        job_id="job_ren_01",
        source_type="uploaded_media",
        source_uri="temp/jobs/job_ren_01/input.mp4",
        title="Render Test",
        workspace=ws,
        job_config=JobConfig(subtitle_preset="clean_karaoke"),
        target_clip_id="clip_02",
        clip_overrides=ClipOverrides(
            subtitle_preset="boxed_highlight",
            word_edits=[
                WordEdit(
                    start_ms=int(round(w0.start * 1000)),
                    end_ms=int(round(w0.end * 1000)),
                    text="Klipers",
                ),
                WordEdit(
                    start_ms=int(round(w1.start * 1000)),
                    end_ms=int(round(w1.end * 1000)),
                    text="",
                ),
            ],
        ),
    )
    poster_01_mtime = poster_01.stat().st_mtime_ns
    poster_02_mtime = poster_02.stat().st_mtime_ns
    polished = adapter.run(ctx_polish)
    assert [o.clip_id for o in polished.outputs] == ["clip_01", "clip_02"]
    assert polished.outputs[0].poster_path == "output/clip_01.jpg"
    assert polished.outputs[1].poster_path == "output/clip_02.jpg"
    assert poster_01.stat().st_mtime_ns == poster_01_mtime
    assert poster_02.stat().st_mtime_ns > poster_02_mtime
    ass_02 = ws.resolve_artifact_path("output/clip_02.ass").read_text(encoding="utf-8")
    assert "Klipers" in ass_02
    assert w1.word not in ass_02


def test_live_renderer_poster_extraction_failure_is_non_fatal(tmp_path: Path) -> None:
    ws = JobWorkspace(tmp_path / "jobs", "job_ren_poster_fail")
    ws.ensure_dirs()
    raw_01 = ws.resolve_artifact_path("clips_raw/clip_01.mp4")
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=navy:s=640x360:d=1.5",
            "-c:v", "libx264", "-preset", "ultrafast",
            str(raw_01),
        ],
        check=True,
        capture_output=True,
    )
    ws.write_json_artifact(
        "02_transcript.json",
        TranscriptArtifact(
            provider="deepgram",
            language="en",
            stage="word_precise",
            segments=[TranscriptSegment(id="S001", start=0.0, end=1.5, text="Test")],
        ),
    )
    ws.write_json_artifact(
        "04_clips_raw.json",
        RawClipsArtifact(
            fetcher_adapter="ytdlp_ffmpeg_clip_fetcher",
            clips=[
                RawClipItem(
                    clip_id="clip_01",
                    raw_path="clips_raw/clip_01.mp4",
                    buffer_start_sec=0.0,
                    buffer_end_sec=1.5,
                    trim_start_sec=0.0,
                    trim_end_sec=1.5,
                    spans=[ClipSpan(start=0.0, end=1.5, segment_ids=["S001"])],
                )
            ],
        ),
    )
    ws.write_json_artifact(
        "04_crop_plan.json",
        CropPlanArtifact(
            reframer_adapter="scene_face_reframer",
            plans=[
                ClipCropPlan(
                    clip_id="clip_01",
                    source_width=640,
                    source_height=360,
                    shots=[
                        CropShot(
                            start=0.0,
                            end=1.5,
                            layout="single_face",
                            regions=[CropRegion(x=0.1, y=0.0, width=0.3164, height=1.0)],
                        )
                    ],
                )
            ],
        ),
    )

    def failing_poster_runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if any(str(arg).endswith(".jpg") for arg in cmd):
            ws.resolve_artifact_path("output/clip_01.jpg").write_bytes(b"partial")
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="simulated poster failure")
        return subprocess.run(cmd, **kwargs)

    adapter = LiveRendererAdapter(
        cmd_runner=failing_poster_runner,
        settings_provider=lambda: Settings(
            renderer_output_width=360,
            renderer_output_height=640,
            renderer_preset="ultrafast",
            renderer_threads=2,
        ),
    )
    ctx = BlockContext(
        job_id="job_ren_poster_fail",
        source_type="uploaded_media",
        source_uri="temp/jobs/job_ren_poster_fail/input.mp4",
        title="Poster Fallback Test",
        workspace=ws,
        job_config=JobConfig(subtitle_preset="none"),
    )
    manifest = adapter.run(ctx)
    assert len(manifest.outputs) == 1
    assert manifest.outputs[0].poster_path is None
    assert ws.resolve_artifact_path("output/clip_01.mp4").is_file()
    assert not ws.resolve_artifact_path("output/clip_01.jpg").exists()


@pytest.mark.parametrize(
    ("target_clip_id", "fail_clip", "returncode", "error"),
    [
        ("clip_01", "clip_01", 1, "ffmpeg render failed for clip_01"),
        ("clip_01", "clip_01", 0, "missing or empty"),
        ("clip_01", None, 0, None),
    ],
    ids=["single-ffmpeg-failure", "single-empty-mp4", "poster-failure"],
)
def test_live_renderer_stages_single_clip_outputs_before_publication(
    tmp_path: Path,
    target_clip_id: str | None,
    fail_clip: str | None,
    returncode: int,
    error: str | None,
) -> None:
    ws = JobWorkspace(tmp_path, "job_render_staging")
    ws.ensure_dirs()
    clip_ids = ["clip_01", "clip_02"]
    for clip_id in clip_ids:
        ws.resolve_artifact_path(f"clips_raw/{clip_id}.mp4").write_bytes(b"raw")
    ws.write_json_artifact(
        "02_transcript.json",
        TranscriptArtifact(
            provider="deepgram",
            language="en",
            stage="word_precise",
            segments=[TranscriptSegment(id="S001", start=0.0, end=1.5, text="Test")],
        ),
    )
    ws.write_json_artifact(
        "04_clips_raw.json",
        RawClipsArtifact(
            fetcher_adapter="test",
            clips=[
                RawClipItem(
                    clip_id=clip_id, raw_path=f"clips_raw/{clip_id}.mp4",
                    buffer_start_sec=0.0, buffer_end_sec=1.5,
                    trim_start_sec=0.0, trim_end_sec=1.5,
                )
                for clip_id in clip_ids
            ],
        ),
    )
    ws.write_json_artifact(
        "04_crop_plan.json",
        CropPlanArtifact(
            reframer_adapter="test",
            plans=[
                ClipCropPlan(
                    clip_id=clip_id, source_width=640, source_height=360,
                    shots=[
                        CropShot(
                            start=0.0, end=1.5, layout="single_face",
                            regions=[CropRegion(x=0.1, y=0.0, width=0.3164, height=1.0)],
                        )
                    ],
                )
                for clip_id in clip_ids
            ],
        ),
    )
    old_outputs = [
        RenderedClipItem(
            clip_id=clip_id,
            subtitle_path=f"output/{clip_id}.ass",
            output_path=f"output/{clip_id}.mp4",
            poster_path=f"output/{clip_id}.jpg",
            duration_sec=1.5,
            file_size_bytes=3,
        )
        for clip_id in clip_ids
    ]
    for clip_id in clip_ids:
        for ext in ("ass", "mp4", "jpg"):
            ws.resolve_artifact_path(f"output/{clip_id}.{ext}").write_bytes(b"old")
    manifest_path = ws.write_json_artifact(
        "06_render_manifest.json",
        RenderManifestArtifact(renderer_adapter="test", outputs=old_outputs),
    )
    prior_files = {
        path: path.read_bytes() for path in [*ws.output_dir.iterdir(), manifest_path]
    }
    rendered: list[str] = []

    def cmd_runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "ffprobe":
            return subprocess.CompletedProcess(cmd, 0, stdout='{"streams": []}', stderr="")
        assert Path(kwargs["cwd"]) == ws.job_dir
        rel = Path(cmd[-1])
        assert rel.parts[0] == "output"
        assert rel.parts[1].startswith(".tmp_render_")
        path = ws.job_dir / rel
        assert {file: file.read_bytes() for file in prior_files} == prior_files
        if rel.suffix == ".jpg":
            path.write_bytes(b"partial poster")
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="poster failed")

        assert rel.suffix == ".mp4"
        assert path.with_suffix(".ass").is_file()
        rendered.append(rel.stem)
        if rel.stem == fail_clip:
            path.write_bytes(b"partial video" if returncode else b"")
            return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr="render failed")
        path.write_bytes(b"new video")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    ctx = BlockContext(
        job_id=ws.job_id,
        source_type="uploaded_media",
        source_uri="uploads/input.mp4",
        title="Rerender",
        workspace=ws,
        target_clip_id=target_clip_id,
    )
    adapter = LiveRendererAdapter(cmd_runner=cmd_runner, settings_provider=Settings)
    if error:
        with pytest.raises(RuntimeError, match=error):
            adapter.run(ctx)
        assert {path: path.read_bytes() for path in prior_files} == prior_files
    else:
        manifest = adapter.run(ctx)
        assert ws.resolve_artifact_path("output/clip_01.mp4").read_bytes() == b"new video"
        assert ws.resolve_artifact_path("output/clip_01.ass").read_text().startswith("[Script Info]")
        assert not ws.has_artifact("output/clip_01.jpg")
        assert manifest.outputs[0].subtitle_path == "output/clip_01.ass"
        assert manifest.outputs[0].output_path == "output/clip_01.mp4"
        assert manifest.outputs[0].poster_path is None
        assert manifest.outputs[1:] == old_outputs[1:]
        assert RenderManifestArtifact.model_validate_json(manifest_path.read_bytes()) == manifest

    assert rendered == ([target_clip_id] if target_clip_id else clip_ids)
    assert not list(ws.output_dir.glob(".tmp_render_*"))


def test_generate_ass_subtitles_intersects_words_per_span() -> None:
    spans = [
        ClipSpan(start=10.0, end=20.0, segment_ids=["S001"]),
        ClipSpan(start=35.0, end=45.0, segment_ids=["S003"]),
    ]
    tx = TranscriptArtifact(
        provider="deepgram",
        language="en",
        stage="word_precise",
        segments=[
            TranscriptSegment(
                id="S001",
                start=9.0,
                end=22.0,
                speaker="speaker_0",
                text="Enclose tail gap",
                words=[
                    # Encloses a short sub-interval? No, spans[0] is 10..20: test word starting before span
                    WordTimestamp(word="Lead", start=9.5, end=10.8, speaker="speaker_0"),
                    # Word ending in gap (19.2..21.0) must clamp to Span 0 end (10.0), NOT clip_dur (20.0)
                    WordTimestamp(word="Tail", start=19.2, end=21.0, speaker="speaker_0"),
                    # Word touching gap boundary only (20.0..20.5) must be excluded
                    WordTimestamp(word="GapEdge", start=20.0, end=20.5, speaker="speaker_0"),
                    # Word straddling gap [19.6..36.2] -> larger overlap is in Span 1 (1.2s vs 0.4s), emitted once
                    WordTimestamp(word="Bridge", start=19.6, end=36.2, speaker="speaker_0"),
                ],
            ),
            TranscriptSegment(
                id="S003",
                start=33.0,
                end=46.0,
                speaker="speaker_0",
                text="Enter done",
                words=[
                    # Word starting in gap (34.0..35.8) must start at Span 1 offset (10.0), NOT 0.0
                    WordTimestamp(word="Enter", start=34.0, end=35.8, speaker="speaker_0"),
                    WordTimestamp(word="Done", start=44.2, end=46.0, speaker="speaker_0"),
                ],
            ),
        ],
    )
    ass = generate_ass_subtitles(
        tx,
        trim_start_sec=10.0,
        trim_end_sec=45.0,
        spans=spans,
        words_per_caption=1,
        subtitle_preset="viral_pop",
    )
    dialogues = [line for line in ass.splitlines() if line.startswith("Dialogue: ")]
    by_text = {line.split(",,", 1)[1]: line for line in dialogues}

    assert any("Lead" in k for k in by_text)
    lead_line = next(v for k, v in by_text.items() if "Lead" in k)
    assert "0:00:00.00,0:00:00.95" in lead_line

    tail_line = next(v for k, v in by_text.items() if "Tail" in k)
    assert "0:00:09.20,0:00:10.15" in tail_line
    assert r"{\kf80}Tail" in tail_line

    assert not any("GapEdge" in k for k in by_text)

    bridge_lines = [line for line in dialogues if "Bridge" in line]
    assert len(bridge_lines) == 1
    assert "0:00:10.00,0:00:11.35" in bridge_lines[0]

    enter_line = next(v for k, v in by_text.items() if "Enter" in k)
    assert "0:00:10.00,0:00:10.95" in enter_line

    done_line = next(v for k, v in by_text.items() if "Done" in k)
    assert "0:00:19.20,0:00:20.00" in done_line

    # Word enclosing an entire short span [10.0..10.6] is preserved
    short_spans = [ClipSpan(start=10.0, end=10.6, segment_ids=["S001"])]
    tx_short = TranscriptArtifact(
        provider="deepgram",
        language="en",
        stage="word_precise",
        segments=[
            TranscriptSegment(
                id="S001",
                start=9.5,
                end=11.0,
                text="Wide",
                words=[WordTimestamp(word="Wide", start=9.5, end=11.0)],
            )
        ],
    )
    ass_short = generate_ass_subtitles(
        tx_short, trim_start_sec=10.0, trim_end_sec=10.6, spans=short_spans
    )
    assert "Dialogue: 0,0:00:00.00,0:00:00.60," in ass_short
    assert "Wide" in ass_short

    # Hook-first out-of-order spans emit dialogues in ascending clip-local time
    hook_spans = [
        ClipSpan(start=35.0, end=37.0, segment_ids=["S002"]),
        ClipSpan(start=10.0, end=12.0, segment_ids=["S001"]),
    ]
    tx_hook = TranscriptArtifact(
        provider="deepgram",
        language="en",
        stage="word_precise",
        segments=[
            TranscriptSegment(
                id="S001",
                start=10.0,
                end=12.0,
                text="Second",
                words=[WordTimestamp(word="Second", start=10.5, end=11.5)],
            ),
            TranscriptSegment(
                id="S002",
                start=35.0,
                end=37.0,
                text="First",
                words=[WordTimestamp(word="First", start=35.5, end=36.5)],
            ),
        ],
    )
    ass_hook = generate_ass_subtitles(
        tx_hook,
        trim_start_sec=10.0,
        trim_end_sec=37.0,
        spans=hook_spans,
        words_per_caption=1,
    )
    hook_dialogues = [line for line in ass_hook.splitlines() if line.startswith("Dialogue: ")]
    assert len(hook_dialogues) == 2
    assert "0:00:00.50" in hook_dialogues[0] and "First" in hook_dialogues[0]
    assert "0:00:02.50" in hook_dialogues[1] and "Second" in hook_dialogues[1]


def test_has_audio_stream_raises_on_missing_ffprobe_error_or_bad_json(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.mp4"
    adapter_missing = LiveRendererAdapter()
    with pytest.raises(FileNotFoundError):
        adapter_missing._has_audio_stream(missing)

    existing = tmp_path / "clip.mp4"
    existing.write_bytes(b"FAKE")

    # Non-zero ffprobe exit MUST raise RuntimeError (never silently return False)
    adapter_nonzero = LiveRendererAdapter(
        cmd_runner=lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 1, stdout="", stderr="moov atom not found"
        )
    )
    with pytest.raises(RuntimeError, match="ffprobe audio stream check failed"):
        adapter_nonzero._has_audio_stream(existing)

    # Invalid JSON MUST raise RuntimeError
    adapter_bad_json = LiveRendererAdapter(
        cmd_runner=lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout="not-json", stderr=""
        )
    )
    with pytest.raises(RuntimeError, match="invalid JSON"):
        adapter_bad_json._has_audio_stream(existing)

    # Valid JSON missing streams list MUST raise RuntimeError
    adapter_malformed = LiveRendererAdapter(
        cmd_runner=lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout='{"format": {}}', stderr=""
        )
    )
    with pytest.raises(RuntimeError, match="malformed streams payload"):
        adapter_malformed._has_audio_stream(existing)

    # Only verified exit 0 + valid JSON with empty streams returns False
    adapter_silent = LiveRendererAdapter(
        cmd_runner=lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout='{"streams": []}', stderr=""
        )
    )
    assert adapter_silent._has_audio_stream(existing) is False

    # Verified audio stream returns True
    adapter_audio = LiveRendererAdapter(
        cmd_runner=lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout='{"streams": [{"codec_type": "audio"}]}', stderr=""
        )
    )
    assert adapter_audio._has_audio_stream(existing) is True


def test_live_renderer_independent_per_clip_publication_and_audio_loss_and_1080p_guards(
    tmp_path: Path,
) -> None:
    from app.tools.clipper.contracts.schemas import ClipOverrides

    ws = JobWorkspace(tmp_path, "job_render_per_clip")
    ws.ensure_dirs()
    clip_ids = ["clip_01", "clip_02"]
    for cid in clip_ids:
        ws.resolve_artifact_path(f"clips_raw/{cid}.mp4").write_bytes(b"raw")
    ws.write_json_artifact(
        "02_transcript.json",
        TranscriptArtifact(
            provider="deepgram",
            language="en",
            stage="word_precise",
            segments=[TranscriptSegment(id="S001", start=0.0, end=1.5, text="Test")],
        ),
    )
    ws.write_json_artifact(
        "04_clips_raw.json",
        RawClipsArtifact(
            fetcher_adapter="test",
            clips=[
                RawClipItem(
                    clip_id=cid,
                    raw_path=f"clips_raw/{cid}.mp4",
                    buffer_start_sec=0.0,
                    buffer_end_sec=1.5,
                    trim_start_sec=0.0,
                    trim_end_sec=1.5,
                    video_width=1280,
                    video_height=720,
                )
                for cid in clip_ids
            ],
        ),
    )
    ws.write_json_artifact(
        "04_crop_plan.json",
        CropPlanArtifact(
            reframer_adapter="test",
            plans=[
                ClipCropPlan(
                    clip_id=cid,
                    source_width=1280,
                    source_height=720,
                    shots=[
                        CropShot(
                            start=0.0,
                            end=1.5,
                            layout="single_face",
                            regions=[CropRegion(x=0.1, y=0.0, width=0.3164, height=1.0)],
                        )
                    ],
                )
                for cid in clip_ids
            ],
        ),
    )

    # 1. Per-clip independent publication: clip_01 publishes to output/ + 06_render_manifest.json
    #    even when clip_02 fails during the same multi-clip batch!
    def partial_fail_runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "ffprobe":
            return subprocess.CompletedProcess(
                cmd, 0, stdout='{"streams": [{"codec_type": "audio"}]}', stderr=""
            )
        rel = Path(cmd[-1])
        target = ws.job_dir / rel
        if rel.suffix == ".jpg":
            target.write_bytes(b"\xff\xd8poster")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if rel.stem == "clip_02":
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="clip_02 codec boom")
        target.write_bytes(b"rendered_clip_01")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    adapter = LiveRendererAdapter(cmd_runner=partial_fail_runner, settings_provider=Settings)
    ctx_batch = BlockContext(
        job_id=ws.job_id,
        source_type="uploaded_media",
        source_uri="uploads/input.mp4",
        title="Per Clip Pub",
        workspace=ws,
    )
    with pytest.raises(RuntimeError, match="clip_02"):
        adapter.run(ctx_batch)

    assert ws.resolve_artifact_path("output/clip_01.mp4").read_bytes() == b"rendered_clip_01"
    assert ws.resolve_artifact_path("output/clip_01.ass").is_file()
    assert ws.resolve_artifact_path("output/clip_01.jpg").is_file()
    assert not ws.resolve_artifact_path("output/clip_02.mp4").exists()
    persisted_manifest = ws.read_json_artifact("06_render_manifest.json", RenderManifestArtifact)
    assert [o.clip_id for o in persisted_manifest.outputs] == ["clip_01"]
    assert not list(ws.output_dir.glob(".tmp_render_*"))

    # 2. Post-render audio loss check fails loudly and does NOT overwrite published clip_01
    def audio_lost_runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "ffprobe":
            probed = str(cmd[-1])
            if "clips_raw" in probed:
                return subprocess.CompletedProcess(
                    cmd, 0, stdout='{"streams": [{"codec_type": "audio"}]}', stderr=""
                )
            # Rendered output silently lost audio!
            return subprocess.CompletedProcess(cmd, 0, stdout='{"streams": []}', stderr="")
        rel = Path(cmd[-1])
        (ws.job_dir / rel).write_bytes(b"muted_output")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    adapter_audio_loss = LiveRendererAdapter(cmd_runner=audio_lost_runner, settings_provider=Settings)
    with pytest.raises(RuntimeError, match="lost its audio stream"):
        adapter_audio_loss.run(
            BlockContext(
                job_id=ws.job_id,
                source_type="uploaded_media",
                source_uri="uploads/input.mp4",
                title="Audio Loss",
                workspace=ws,
                target_clip_id="clip_01",
            )
        )
    assert ws.resolve_artifact_path("output/clip_01.mp4").read_bytes() == b"rendered_clip_01"

    # 3. Honest 1080p guard rejects upscaling a 720p RawClipItem (both job_config & clip_overrides)
    with pytest.raises(ValueError, match="Cannot render honest 1080p from a lower-resolution raw clip"):
        adapter.run(
            BlockContext(
                job_id=ws.job_id,
                source_type="uploaded_media",
                source_uri="uploads/input.mp4",
                title="Fake 1080p",
                workspace=ws,
                job_config=JobConfig(output_resolution="1080p"),
            )
        )
    with pytest.raises(ValueError, match="Cannot render honest 1080p from a lower-resolution raw clip"):
        adapter.run(
            BlockContext(
                job_id=ws.job_id,
                source_type="uploaded_media",
                source_uri="uploads/input.mp4",
                title="Fake 1080p Override",
                workspace=ws,
                job_config=JobConfig(output_resolution="720p"),
                target_clip_id="clip_01",
                clip_overrides=ClipOverrides(output_resolution="1080p"),
            )
        )



@pytest.mark.parametrize("style", [
    {"vertical_position_pct": 4.9}, {"vertical_position_pct": 90.1},
    {"text_color": "&HFFFFFF"}, {"highlight_color": "#12345g"},
    {"font_size_scale": 0.59}, {"font_size_scale": 1.61},
    {"words_per_caption": 0}, {"words_per_caption": 9},
])
def test_invalid_subtitle_style_rejected(style):
    with pytest.raises(ValueError):
        ClipOverrides(subtitle_style=style)


def test_subtitle_style_overrides_apply_to_ass_and_preserve_preset_defaults():
    transcript = TranscriptArtifact(
        provider="test", language="en", stage="word_precise",
        segments=[TranscriptSegment(id="S001", start=0.0, end=2.0, text="One two three")],
    )
    kwargs = dict(trim_start_sec=0.0, trim_end_sec=2.0, play_res_y=1000,
                  subtitle_preset="clean_karaoke", silence_gap_sec=2.0)
    baseline = generate_ass_subtitles(transcript, **kwargs)
    assert generate_ass_subtitles(transcript, subtitle_style=SubtitleStyleOverrides(), **kwargs) == baseline
    assert "Noto Sans,46,&H00A0FF00,&H00FFFFFF," in baseline
    assert baseline.count("Dialogue:") == 1

    style = SubtitleStyleOverrides(
        vertical_position_pct=25, text_color="#123456", highlight_color="#aabbcc",
        font_size_scale=1.5, uppercase=True, words_per_caption=1,
    )
    styled = generate_ass_subtitles(transcript, subtitle_style=style, **kwargs)
    assert "Noto Sans,69,&H00CCBBAA,&H00563412," in styled
    assert ",40,40,250,1" in styled
    assert styled.count("Dialogue:") == 3
    assert all(word in styled for word in ("ONE", "TWO", "THREE"))
    assert "Dialogue:" not in generate_ass_subtitles(
        transcript, **{**kwargs, "subtitle_preset": "none"}, subtitle_style=style
    )
