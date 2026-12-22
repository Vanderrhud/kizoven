"""Media timeline, pinned fonts, sequential reframing, and subtitle-only exports."""

import hashlib
import io
import json
import shutil
import subprocess
import tarfile
from pathlib import Path
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from app.tools.clipper.blocks.base import BlockContext, BlockRegistry
from app.tools.clipper.blocks.reframer import LiveReframerAdapter
from app.tools.clipper.blocks.renderer import (
    _crop_box_for_aspect,
    build_ffmpeg_filtergraph,
    format_ass_timestamp,
    generate_ass_subtitles,
    resolve_pinned_fonts_dir,
)
from app.tools.clipper.compute.adapter import build_app_code_bundle
from app.platform.config import Settings
from app.tools.clipper.contracts.schemas import (
    TIMELINE_TICKS_PER_SEC,
    ClipCandidate,
    ClipCropPlan,
    ClipOverrides,
    ClipSpan,
    ClipsPlanArtifact,
    CropPlanArtifact,
    CropRegion,
    CropShot,
    RawClipItem,
    RawClipsArtifact,
    SubtitlePreset,
    TranscriptArtifact,
    TranscriptSegment,
    WordTimestamp,
    apply_clip_trim_overrides,
    compute_clip_trim_bounds,
    map_global_interval_to_clip_spans,
    map_global_to_clip_time,
    seconds_to_ticks,
    ticks_to_ass_centiseconds,
    ticks_to_seconds,
    total_spans_duration,
)
from app.platform.storage.workspace import JobWorkspace
from app.tools.clipper.runner import AttemptStorage, JobRunner

ROOT = Path(__file__).resolve().parents[2]
API_FONTS = ROOT / "kizoven-api/app/assets/fonts"
BROWSER_FONTS = ROOT / "kizoven-app/public/fonts"


def test_tick_mapping_stitches_fractional_spans_exactly() -> None:
    assert TIMELINE_TICKS_PER_SEC == 90_000
    assert seconds_to_ticks(0.1 + 0.2) == 27_000
    assert seconds_to_ticks(1 / 3) == 30_000
    assert ticks_to_seconds(30_000) == 1 / 3

    spans = [
        ClipSpan(start=start, end=start + 1 / 3, segment_ids=["S001"])
        for start in (0.0, 3.0, 5.0)
    ]
    assert total_spans_duration(spans) == 1.0
    assert map_global_to_clip_time(5.0, spans) == 2 / 3
    assert map_global_to_clip_time(5.0 + 1 / 3, spans) == 1.0
    assert map_global_to_clip_time(1.0, spans) is None
    assert map_global_interval_to_clip_spans(1 / 3, 5.1, spans) == [
        (1 / 3, 2 / 3), (2 / 3, ticks_to_seconds(69_000)),
    ]
    assert map_global_interval_to_clip_spans(5.0, 5.3, spans, clip_dur=0.7) == [(2 / 3, 0.7)]

    adjacent = [
        ClipSpan(start=0.1, end=0.1 + 0.2, segment_ids=["S001"]),
        ClipSpan(start=0.3, end=0.4, segment_ids=["S002"]),
    ]
    assert map_global_interval_to_clip_spans(0.15, 0.36, adjacent, coalesce_contiguous=True) == [
        (0.05, 0.26)
    ]
    assert map_global_interval_to_clip_spans(0.3, 0.3, adjacent, allow_point=True) == [(0.2, 0.25)]


def test_trim_checks_integer_minimum_and_source_end() -> None:
    spans = [ClipSpan(start=0.0, end=2.0, segment_ids=["S001"])]
    adjusted = apply_clip_trim_overrides(
        spans, ClipOverrides(trim_start_sec=0.1 + 0.2, trim_end_sec=1.3),
        source_duration_sec=1.3,
    )
    assert (adjusted[0].start, adjusted[0].end) == (0.3, 1.3)
    assert spans[0].start == 0.0
    with pytest.raises(ValueError, match="exceeds source duration"):
        apply_clip_trim_overrides(
            spans, ClipOverrides(trim_end_sec=ticks_to_seconds(seconds_to_ticks(1.3) + 1)),
            source_duration_sec=1.3,
        )
    with pytest.raises(ValueError, match="must be at least"):
        apply_clip_trim_overrides(spans, ClipOverrides(trim_start_sec=0.3001, trim_end_sec=1.3))
    source_end = ticks_to_seconds(117_001)
    bounds = compute_clip_trim_bounds(spans, source_duration_sec=source_end)
    assert bounds["max_trim_end_sec"] == source_end
    assert apply_clip_trim_overrides(
        spans, ClipOverrides(trim_end_sec=bounds["max_trim_end_sec"]), source_duration_sec=source_end,
    )[0].end == source_end


@pytest.mark.parametrize(
    ("ticks", "centiseconds", "formatted"),
    [
        (-900, 0, "0:00:00.00"),
        (449, 0, "0:00:00.00"),
        (450, 1, "0:00:00.01"),
        (900, 1, "0:00:00.01"),
        (1_350, 2, "0:00:00.02"),
        (324_000_000, 360_000, "1:00:00.00"),
    ],
)
def test_ass_centisecond_boundaries(ticks: int, centiseconds: int, formatted: str) -> None:
    assert ticks_to_ass_centiseconds(ticks) == centiseconds
    assert format_ass_timestamp(ticks_to_seconds(ticks)) == formatted


def _transcript(*words: WordTimestamp) -> TranscriptArtifact:
    return TranscriptArtifact(
        provider="test", language="en", stage="word_precise",
        segments=[
            TranscriptSegment(
                id="S001", start=0.0, end=2.0,
                text=" ".join(word.word for word in words), words=list(words),
            )
        ],
    )


def test_ass_locks_word_and_gap_durations_at_half_centiseconds() -> None:
    transcript = _transcript(
        WordTimestamp(word="One", start=0.3, end=0.1 + 0.2 + 0.105),
        WordTimestamp(word="Two", start=0.425, end=0.555),
    )
    ass = generate_ass_subtitles(transcript, trim_start_sec=0.0, trim_end_sec=2.0)
    assert r"{\kf11}One{\k2} {\kf13}Two" in ass
    assert "Dialogue: 0,0:00:00.30,0:00:00.71," in ass


def test_pinned_fonts_match_the_manifest_and_worker_bundle(tmp_path: Path) -> None:
    manifest = (API_FONTS / "manifest.json").read_bytes()
    assert manifest == (BROWSER_FONTS / "manifest.json").read_bytes()
    parsed = json.loads(manifest)
    assert parsed["presets"] == {
        "viral_pop": "Lato Black", "boxed_highlight": "Lato Black", "clean_karaoke": "Noto Sans",
    }
    assert {font["filename"]: (font["family"], font["style"]) for font in parsed["fonts"]} == {
        "Lato-Black.ttf": ("Lato Black", "Black"),
        "NotoSans-Bold.ttf": ("Noto Sans", "Bold"),
        "NotoSans-Regular.ttf": ("Noto Sans", "Regular"),
    }
    assert (API_FONTS / "OFL.txt").read_bytes() == (BROWSER_FONTS / "OFL.txt").read_bytes()
    dockerfile_text = (ROOT / "kizoven-api/app/tools/clipper/compute/e2b_template/Dockerfile").read_text(encoding="utf-8")
    with tarfile.open(fileobj=io.BytesIO(build_app_code_bundle()), mode="r:gz") as bundle:
        assert bundle.extractfile("app/assets/fonts/manifest.json").read() == manifest
        names = bundle.getnames()
        for font in parsed["fonts"]:
            assert font["license"] == "OFL.txt"
            data = (API_FONTS / font["filename"]).read_bytes()
            assert data == (BROWSER_FONTS / font["filename"]).read_bytes()
            assert hashlib.sha256(data).hexdigest() == font["sha256"]
            assert f"app/assets/fonts/{font['filename']}" not in names
            assert f"{font['sha256']}  /opt/autoclipper/fonts/{font['filename']}" in dockerfile_text
    assert resolve_pinned_fonts_dir() == API_FONTS
    assert resolve_pinned_fonts_dir(str(BROWSER_FONTS)) == BROWSER_FONTS
    assert resolve_pinned_fonts_dir(str(tmp_path)) is None


def _crop_plan(layout: str = "center_crop") -> ClipCropPlan:
    return ClipCropPlan(
        clip_id="clip_01", source_width=640, source_height=480,
        shots=[
            CropShot(
                start=0.0, end=2.0, layout=layout,
                regions=[CropRegion(x=0.0, y=0.0, width=1.0, height=1.0)],
            )
        ],
    )


def test_filtergraph_escapes_ass_path_and_fontsdir() -> None:
    plan = _crop_plan()
    graph, _ = build_ffmpeg_filtergraph(
        plan, out_w=144, out_h=256, ass_rel_path="say'hi:[a],b;.ass", fonts_dir=Path(r"my\fonts"),
    )
    assert graph.endswith(r",ass=say\\\'hi\\:\[a\]\,b\;.ass:fontsdir=my\\\\fonts")
    graph, _ = build_ffmpeg_filtergraph(plan, out_w=144, out_h=256, ass_rel_path="clip.ass")
    assert graph.endswith(",ass=clip.ass")
    graph, _ = build_ffmpeg_filtergraph(plan, out_w=144, out_h=256, fonts_dir=API_FONTS)
    assert "fontsdir" not in graph


@pytest.mark.parametrize(
    ("src_w", "src_h", "aspect", "expected"),
    [(641, 361, 0.5, (180, 360, 230, 0)), (361, 641, 2.0, (360, 180, 0, 230))],
)
def test_crop_geometry_aligns_centers_and_odd_source_edges(
    src_w: int, src_h: int, aspect: float, expected: tuple[int, int, int, int]
) -> None:
    centered = CropRegion(x=0.0, y=0.0, width=1.0, height=1.0)
    assert _crop_box_for_aspect(centered, src_w=src_w, src_h=src_h, target_aspect=aspect) == expected
    edge = CropRegion(x=0.9, y=0.9, width=0.1, height=0.1)
    w, h, x, y = _crop_box_for_aspect(edge, src_w=src_w, src_h=src_h, target_aspect=aspect)
    assert all(value % 2 == 0 for value in (w, h, x, y))
    assert x == (src_w - w) // 2 * 2
    assert y == (src_h - h) // 2 * 2


def test_fit_blur_keeps_explicit_scale_crop_and_blur() -> None:
    graph, is_complex = build_ffmpeg_filtergraph(_crop_plan("fit_blur"), out_w=144, out_h=256)
    assert is_complex
    assert "scale=144:256:force_original_aspect_ratio=increase,crop=144:256,boxblur=20:5" in graph


def test_proxy_focal_samples_keep_100ms_pairs_and_clamp_to_shot(monkeypatch: pytest.MonkeyPatch) -> None:
    frames = {}
    for idx in (5, 6, 10, 11, 15, 16, 20, 21):
        _, jpeg = cv2.imencode(".jpg", np.full((8, 8, 3), idx, dtype=np.uint8))
        frames[idx] = jpeg.tobytes()

    adapter = LiveReframerAdapter()
    seen = []

    def track_pair(**sample):
        seen.append((int(sample["frame_t"][0, 0, 0]), int(sample["frame_t100"][0, 0, 0])))
        return 0.5

    monkeypatch.setattr(adapter, "_detect_faces_360p", lambda frame: None)
    monkeypatch.setattr("app.tools.clipper.blocks.reframer.select_active_speaker_face_center", track_pair)
    assert adapter._sample_shot_focal_center_from_proxy(
        frames, shot_start=0.51, shot_end=1.99, active_speaker=None, speaker_x_memory={},
    ) == [0.5]
    assert seen == [(10, 11), (10, 11), (15, 16)]
    seen.clear()
    adapter._sample_shot_focal_center_from_proxy(
        frames, shot_start=0.51, shot_end=1.16, active_speaker=None, speaker_x_memory={},
    )
    assert seen == [(10, 11)] * 3


def _run_media(*cmd: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, cwd=cwd)
    assert result.returncode == 0, result.stderr
    return result


@pytest.fixture
def synthetic_clip(tmp_path: Path) -> Path:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and FFprobe are needed for live media checks")
    video = tmp_path / "input.mp4"
    _run_media(
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x480:r=25:d=2",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-c:v", "libx264", "-threads", "2", "-c:a", "aac", "-shortest", str(video),
    )
    return video


def _raw_clip() -> RawClipItem:
    return RawClipItem(
        clip_id="clip_01", raw_path="clips_raw/clip_01.mp4",
        buffer_start_sec=0.0, buffer_end_sec=2.0, trim_start_sec=0.0, trim_end_sec=2.0,
        spans=[ClipSpan(start=0.0, end=2.0, segment_ids=["S001"])],
    )


def test_live_reframer_uses_one_proxy_without_opencv_seeks(
    synthetic_clip: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_capture(*args: object) -> None:
        pytest.fail("Sequential proxy must not open an OpenCV capture")

    monkeypatch.setattr(cv2, "VideoCapture", unexpected_capture)
    adapter = LiveReframerAdapter()
    original_decode = adapter._decode_sequential_proxy

    def check_proxy(*args, **kwargs):
        decoded = original_decode(*args, **kwargs)
        assert decoded is not None
        _, frames = decoded
        assert set(frames) == {0, 1, 5, 6, 10, 11, 15, 16}
        jpeg = cv2.imdecode(np.frombuffer(frames[0], dtype=np.uint8), cv2.IMREAD_COLOR)
        assert jpeg.shape == (360, 480, 3)
        return decoded

    proxy = Mock(side_effect=check_proxy)
    sample = Mock(wraps=adapter._sample_shot_focal_center_from_proxy)
    monkeypatch.setattr(adapter, "_decode_sequential_proxy", proxy)
    monkeypatch.setattr(adapter, "_sample_shot_focal_center_from_proxy", sample)
    plan = adapter._plan_single_clip(
        _raw_clip(), synthetic_clip, _transcript(WordTimestamp(word="Hi", start=0.2, end=0.6)),
        Settings(),
    )
    proxy.assert_called_once()
    assert sample.called
    assert (plan.source_width, plan.source_height) == (640, 480)
    assert (plan.shots[0].start, plan.shots[-1].end) == (0.0, 2.0)


@pytest.mark.parametrize("exit_code", [None, 0, 1], ids=["missing", "empty", "failed"])
def test_reframer_falls_back_when_proxy_cannot_decode(
    synthetic_clip: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exit_code: int | None,
) -> None:
    command = "nonexistent-ffmpeg-binary"
    if exit_code is not None:
        executable = tmp_path / "ffmpeg-stub"
        executable.write_text(f"#!/bin/sh\nexit {exit_code}\n")
        executable.chmod(0o700)
        command = str(executable)
    adapter = LiveReframerAdapter(
        ffmpeg_bin=command,
        ffprobe_bin="nonexistent-ffprobe-binary" if exit_code is None else "ffprobe",
    )
    sample = Mock(wraps=adapter._sample_shot_focal_center)
    monkeypatch.setattr(adapter, "_sample_shot_focal_center", sample)
    plan = adapter._plan_single_clip(
        _raw_clip(), synthetic_clip, _transcript(WordTimestamp(word="Hi", start=0.2, end=0.6)),
        Settings(),
    )
    assert sample.called
    assert (plan.source_width, plan.source_height) == (640, 480)
    assert plan.shots[-1].end == 2.0


@pytest.mark.parametrize(("preset", "postscript_name"), [
    ("clean_karaoke", "NotoSans-Bold"), ("viral_pop", "Lato-Black"),
])
def test_live_ass_burn_in_loads_pinned_fonts_from_escaped_directory(
    synthetic_clip: Path, tmp_path: Path, preset: SubtitlePreset, postscript_name: str,
) -> None:
    fonts_dir = tmp_path / r"ofl:\fonts' [pinned],;"
    shutil.copytree(API_FONTS, fonts_dir)
    ass = tmp_path / "it's:[karaoke],;.ass"
    ass.write_text(generate_ass_subtitles(
        _transcript(WordTimestamp(word="Pinned", start=0.2, end=1.2)),
        trim_start_sec=0.0, trim_end_sec=2.0, play_res_x=144, play_res_y=256,
        subtitle_preset=preset,
    ), encoding="utf-8")
    graph, _ = build_ffmpeg_filtergraph(
        _crop_plan(), out_w=144, out_h=256, ass_rel_path=ass.name,
        fonts_dir=resolve_pinned_fonts_dir(str(fonts_dir)),
    )
    output = tmp_path / "burned.mp4"
    result = _run_media(
        "ffmpeg", "-i", str(synthetic_clip), "-filter_threads", "1", "-vf", graph,
        "-c:v", "libx264", "-threads", "2", "-c:a", "copy", str(output), cwd=tmp_path,
    )
    assert "Loading font file" in result.stderr
    assert any("fontselect:" in line and postscript_name in line for line in result.stderr.splitlines())
    probe = _run_media(
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
        "stream=codec_name,width,height,duration", "-of", "json", str(output),
    )
    video, = json.loads(probe.stdout)["streams"]
    assert (video["codec_name"], video["width"], video["height"]) == ("h264", 144, 256)
    assert float(video["duration"]) == pytest.approx(2.0, abs=0.05)


@pytest.mark.parametrize(
    "edit",
    [
        {"subtitle_preset": "boxed_highlight"},
        {"subtitle_style": {"vertical_position_pct": 22.0}},
        {"subtitle_style": {"text_color": "#EFEFEF"}},
        {"subtitle_style": {"highlight_color": "#EDAA00"}},
        {"subtitle_style": {"font_size_scale": 1.25}},
        {"subtitle_style": {"uppercase": True}},
        {"subtitle_style": {"words_per_caption": 3}},
        {"word_edits": [{"start_ms": 100, "end_ms": 500, "text": "Edited"}]},
    ],
)
def test_subtitle_only_rerenders_stage_existing_raw_and_crop(tmp_path: Path, edit: dict) -> None:
    repo = Mock()
    repo.get_job.return_value = {"job_config": {}}
    jobs_dir = tmp_path / "jobs"
    runner = JobRunner(repo, BlockRegistry(), jobs_dir)
    job_id = "job_01"
    original = JobWorkspace(jobs_dir, job_id)
    original.ensure_dirs()
    raw = _raw_clip()
    crop = CropPlanArtifact(reframer_adapter="test", plans=[_crop_plan()])
    original.write_json_artifact("04_crop_plan.json", crop)
    original.write_json_artifact("04_clips_raw.json", RawClipsArtifact(fetcher_adapter="test", clips=[raw]))
    original.write_json_artifact(
        "03_clips_plan.json",
        ClipsPlanArtifact(
            provider="test", model="test",
            clips=[ClipCandidate(
                clip_id=raw.clip_id, title="Clip", hook="Hook", virality_score=80,
                start=0.0, end=2.0, segment_ids=["S001"], spans=raw.spans,
            )],
        ),
    )
    original.resolve_artifact_path(raw.raw_path).write_bytes(b"existing raw media")
    overrides = ClipOverrides.model_validate(edit)
    blocks = runner.compute_clip_required_blocks(job_id, raw.clip_id, overrides)
    assert blocks == ["renderer"]

    workspace = JobWorkspace(tmp_path / "attempt", job_id)
    attempt = AttemptStorage(runner.storage, "attempt_01")
    ctx = BlockContext(
        job_id=job_id, source_type="uploaded_media", source_uri="input.mp4", title="Clip",
        workspace=workspace, target_clip_id=raw.clip_id, clip_overrides=overrides,
    )
    execution_blocks, raw_changed = runner._prepare_clip_attempt(ctx, attempt, blocks[0])
    assert execution_blocks == ("renderer",)
    assert not raw_changed
    assert workspace.resolve_artifact_path(raw.raw_path).read_bytes() == b"existing raw media"
    assert workspace.read_json_artifact("04_clips_raw.json", RawClipsArtifact).clips == [raw]
    assert workspace.read_json_artifact("04_crop_plan.json", CropPlanArtifact) == crop
    assert attempt.read_json(job_id, "04_crop_plan.json") == crop.model_dump()
