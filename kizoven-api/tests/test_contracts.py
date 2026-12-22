"""Unit tests for typed block contracts, safe workspace, and adapter registry."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.tools.clipper.blocks.base import BlockContext, MissingPrerequisiteError
from app.tools.clipper.blocks.stubs import (
    StubClipFetcherAdapter,
    StubCuratorAdapter,
    StubIngestorAdapter,
    StubReframerAdapter,
    StubRendererAdapter,
    StubTranscriberAdapter,
    create_default_registry,
)
from app.tools.clipper.contracts.errors import classify_error
from app.tools.clipper.contracts.schemas import (
    BLOCK_ORDER,
    CaptionCue,
    ClipCandidate,
    ClipOverrides,
    ClipSpan,
    ClipsPlanArtifact,
    CoarseCaptionArtifact,
    HeatmapPeak,
    JobConfig,
    MetaArtifact,
    TranscriptArtifact,
    VideoChapter,
    WordEdit,
    apply_clip_trim_overrides,
    compute_clip_trim_bounds,
    map_global_interval_to_clip_spans,
)
from app.platform.storage.workspace import (
    InvalidArtifactPathError,
    InvalidJobIdError,
    JobWorkspace,
    extract_upload_filename,
    validate_upload_filename,
)


def test_meta_artifact_validates_treasures_and_rejects_local_file() -> None:
    with pytest.raises(ValidationError):
        MetaArtifact(
            job_id="job_01",
            source_type="youtube_url",
            source_uri="https://youtu.be/abc",
            title="Test",
            duration_sec=-5.0,
            ingest_mode="audio_first",
        )

    # Legacy `local_file` is removed from SourceType
    with pytest.raises(ValidationError):
        MetaArtifact(
            job_id="job_legacy",
            source_type="local_file",  # type: ignore[arg-type]
            source_uri="/tmp/sample.mp4",
            title="Legacy",
            duration_sec=60.0,
            ingest_mode="audio_first",
        )

    rich = MetaArtifact(
        job_id="job_02",
        source_type="external_url",
        source_uri="https://example.com/watch/123",
        title="Keynote Talk",
        duration_sec=1800.0,
        ingest_mode="audio_first",
        audio_path="01_audio.mp3",
        caption_path="01_captions.json",
        detected_language="en",
        thumbnail_url="https://example.com/thumb.jpg",
        channel="Tech Conf",
        source_width=1920,
        source_height=1080,
        description_summary="Deep dive into distributed systems.",
        chapters=[VideoChapter(start_time=0.0, end_time=600.0, title="Intro")],
        heatmap_peaks=[HeatmapPeak(start_time=120.0, end_time=145.0, value=0.92)],
    )
    assert rich.source_type == "external_url"
    assert rich.source_width == 1920
    assert rich.heatmap_peaks[0].value == 0.92
    assert rich.chapters[0].title == "Intro"


def test_job_config_defaults_dynamic_clip_range_and_validation() -> None:
    cfg = JobConfig()
    assert cfg.process_mode == "auto"
    assert cfg.min_clips == 1
    assert cfg.max_clips == 5
    assert cfg.framing_mode == "single_smart"
    assert cfg.subtitle_preset == "viral_pop"
    assert cfg.output_resolution == "720p"

    # Supports dynamic clip ranges up to 100 without artificial 15/20 ceilings
    wide = JobConfig(min_clips=18, max_clips=35)
    assert wide.min_clips == 18
    assert wide.max_clips == 35

    with pytest.raises(ValidationError):
        JobConfig(min_clip_sec=60.0, max_clip_sec=30.0)

    with pytest.raises(ValidationError):
        JobConfig(max_clips=0)

    with pytest.raises(ValidationError):
        JobConfig(min_clips=10, max_clips=5)


def test_clip_candidate_supports_multi_span_jump_cuts_and_suggested_framing() -> None:
    jump_clip = ClipCandidate(
        clip_id="clip_01",
        title="Jump-Cut Insight",
        hook="Skip straight to the payoff",
        virality_score=91,
        start=10.0,
        end=60.0,
        segment_ids=["S001", "S002", "S005", "S006"],
        spans=[
            ClipSpan(start=10.0, end=25.0, segment_ids=["S001", "S002"]),
            ClipSpan(start=40.0, end=60.0, segment_ids=["S005", "S006"]),
        ],
        suggested_framing="fit_blur",
    )
    assert len(jump_clip.spans) == 2
    assert jump_clip.suggested_framing == "fit_blur"

    # Contiguous clip auto-populates 1 span
    straight = ClipCandidate(
        clip_id="clip_02",
        title="Straight",
        hook="Hook",
        virality_score=80,
        start=5.0,
        end=20.0,
        segment_ids=["S001"],
    )
    assert len(straight.spans) == 1
    assert straight.spans[0].start == 5.0

    with pytest.raises(ValidationError):
        ClipCandidate(
            clip_id="clip_01",
            title="Bad bounds",
            hook="Hook",
            virality_score=80,
            start=30.0,
            end=20.0,
            segment_ids=["S001"],
        )

    with pytest.raises(ValidationError):
        ClipCandidate(
            clip_id="clip_01",
            title="Bad score",
            hook="Hook",
            virality_score=150,
            start=10.0,
            end=20.0,
            segment_ids=["S001"],
        )


def test_workspace_blocks_traversal_and_writes_atomically(tmp_path: Path) -> None:
    with pytest.raises(InvalidJobIdError):
        JobWorkspace(tmp_path, "../escape")

    ws = JobWorkspace(tmp_path, "job_safe-01")
    ws.ensure_dirs()
    assert ws.clips_raw_dir.is_dir()
    assert ws.output_dir.is_dir()

    with pytest.raises(InvalidArtifactPathError):
        ws.resolve_artifact_path("../outside.json")

    with pytest.raises(InvalidArtifactPathError):
        ws.resolve_artifact_path("/etc/passwd")

    meta = MetaArtifact(
        job_id="job_safe-01",
        source_type="uploaded_media",
        source_uri="temp/jobs/job_safe-01/input.mp4",
        title="Uploaded Video",
        duration_sec=120.5,
        ingest_mode="audio_first",
    )
    written = ws.write_json_artifact("01_meta.json", meta)
    assert written.is_file()
    loaded = ws.read_json_artifact("01_meta.json", MetaArtifact)
    assert loaded == meta
    assert "01_meta.json" in ws.list_artifacts()

    ws.cleanup()
    assert not ws.job_dir.exists()


def test_workspace_list_artifacts_excludes_staged_files(tmp_path: Path) -> None:
    ws = JobWorkspace(tmp_path, "job_staging")
    ws.ensure_dirs()
    published = ["04_clips_raw.json", "clips_raw/clip_01.mp4", "output/clip_01.mp4"]
    staged = [
        ".tmp_manifest",
        "clips_raw/.tmp_fetch_clip_01_test/clip_01.mp4",
        "output/.tmp_render_test/nested/clip_01.jpg",
    ]
    for rel in published + staged:
        path = ws.resolve_artifact_path(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    assert ws.list_artifacts() == published


@pytest.mark.parametrize("filename", ["episode_terbaru.mp4", "my video (1).mp4"])
def test_validate_upload_filename_preserves_valid_names(filename: str) -> None:
    assert validate_upload_filename(filename) == filename


@pytest.mark.parametrize(
    "filename", ["", " \t", ".", "..", "../video.mp4", "sub/video.mp4", "sub\\video.mp4", "a\x00.mp4", "C:video.mp4", "a:b.mp4"]
)
def test_validate_upload_filename_rejects_invalid_names(filename: str) -> None:
    with pytest.raises(InvalidArtifactPathError):
        validate_upload_filename(filename)


@pytest.mark.parametrize(
    "uri",
    [" video.mp4 ", "uploads/video.mp4", "temp/jobs/job_01/video.mp4", "temp/jobs/job_01/uploads/video.mp4"],
)
def test_extract_upload_filename_accepts_supported_refs(uri: str) -> None:
    assert extract_upload_filename(uri, expected_job_id="job_01") == "video.mp4"


@pytest.mark.parametrize(
    "uri",
    [
        "", " \t", "a\x00.mp4", "/etc/passwd", "~/a.mp4", "C:a.mp4", "sub\\a.mp4",
        "https://example.com/a.mp4", "../a.mp4", "uploads/./a.mp4", "uploads/../a.mp4",
        "uploads//a.mp4", "sub/a.mp4", "temp/jobs/invalid job/a.mp4",
        "temp/jobs/job_01/sub/a.mp4", "temp/jobs/other/a.mp4", "temp/jobs/other/uploads/a.mp4",
    ],
)
def test_extract_upload_filename_rejects_invalid_refs(uri: str) -> None:
    with pytest.raises(InvalidArtifactPathError):
        extract_upload_filename(uri, expected_job_id="job_01")


def test_workspace_upload_directory_and_symlink_containment(tmp_path: Path) -> None:
    ws = JobWorkspace(tmp_path, "job_01")
    ws.ensure_dirs()
    assert ws.uploads_dir == ws.job_dir / "uploads"
    assert ws.uploads_dir.is_dir()
    assert ws.resolve_upload_path("my video (1).mp4") == ws.uploads_dir / "my video (1).mp4"

    root_artifact = ws.resolve_artifact_path("01_meta.json")
    root_artifact.touch()
    (ws.uploads_dir / "escape.mp4").symlink_to(root_artifact)
    with pytest.raises(InvalidArtifactPathError):
        ws.resolve_upload_path("escape.mp4")
    with pytest.raises(InvalidArtifactPathError):
        ws.resolve_upload_path("../01_meta.json")

    other_ws = JobWorkspace(tmp_path, "job_02")
    other_ws.job_dir.mkdir()
    other_ws.uploads_dir.symlink_to(ws.uploads_dir, target_is_directory=True)
    with pytest.raises(InvalidArtifactPathError):
        other_ws.resolve_upload_path("video.mp4")


def test_coarse_caption_artifact_rejects_invalid_cue_bounds() -> None:
    with pytest.raises(ValidationError):
        CoarseCaptionArtifact(
            language="id",
            segments=[CaptionCue(id="S001", start=5.0, end=5.0, text="Bad cue")],
        )


def test_registry_lists_six_blocks_and_enforces_prerequisites(tmp_path: Path) -> None:
    registry = create_default_registry()
    blocks = registry.list_blocks()
    assert [b["block_name"] for b in blocks] == list(BLOCK_ORDER)
    assert blocks[0]["active_adapter"] == "ytdlp_local_ingestor"
    assert blocks[0]["mode"] == "live"
    assert blocks[1]["active_adapter"] == "deepgram_nova3_transcriber"
    assert blocks[1]["mode"] == "live"
    assert blocks[2]["active_adapter"] == "multi_llm_curator"
    assert blocks[2]["mode"] == "live"
    assert blocks[3]["active_adapter"] == "ytdlp_ffmpeg_clip_fetcher"
    assert blocks[3]["mode"] == "live"
    assert blocks[4]["active_adapter"] == "scene_face_reframer"
    assert blocks[4]["mode"] == "live"
    assert blocks[5]["active_adapter"] == "ffmpeg_ass_renderer"
    assert blocks[5]["mode"] == "live"

    ws = JobWorkspace(tmp_path, "job_pipe_01")
    ws.ensure_dirs()
    ctx = BlockContext(
        job_id="job_pipe_01",
        source_type="external_url",
        source_uri="https://www.youtube.com/watch?v=test123",
        title="Pipeline Test",
        workspace=ws,
    )

    curator = registry.get_active("curator")
    with pytest.raises(MissingPrerequisiteError):
        curator.check_prerequisites(ws)

    registry.register(StubIngestorAdapter(), activate=True)
    registry.register(StubTranscriberAdapter(), activate=True)
    registry.register(StubCuratorAdapter(), activate=True)
    registry.register(StubClipFetcherAdapter(), activate=True)
    registry.register(StubReframerAdapter(), activate=True)
    registry.register(StubRendererAdapter(), activate=True)

    for block_name in BLOCK_ORDER:
        adapter = registry.get_active(block_name)
        adapter.check_prerequisites(ws)
        adapter.run(ctx)

    artifacts = ws.list_artifacts()
    for expected in (
        "01_meta.json",
        "02_transcript.json",
        "03_clips_plan.json",
        "04_clips_raw.json",
        "04_crop_plan.json",
        "06_render_manifest.json",
    ):
        assert expected in artifacts

    transcript = ws.read_json_artifact("02_transcript.json", TranscriptArtifact)
    plan = ws.read_json_artifact("03_clips_plan.json", ClipsPlanArtifact)
    assert transcript.segments[0].id in plan.clips[0].segment_ids


def test_clip_overrides_trim_bounds_and_error_classification() -> None:
    cfg = JobConfig(keyterms=["Deepgram", "Klipers"])
    assert cfg.keyterms == ["Deepgram", "Klipers"]

    we = WordEdit(start_ms=14200, end_ms=14550, text="Klipers")
    assert we.start_ms == 14200
    with pytest.raises(ValidationError):
        WordEdit(start_ms=15000, end_ms=14000, text="bad")

    multi_spans = [
        ClipSpan(start=10.0, end=25.0, segment_ids=["S001"]),
        ClipSpan(start=40.0, end=50.0, segment_ids=["S002"]),
        ClipSpan(start=70.0, end=90.0, segment_ids=["S003"]),
    ]
    bounds = compute_clip_trim_bounds(multi_spans, source_duration_sec=120.0)
    assert bounds["max_trim_start_sec"] == 24.0
    assert bounds["min_trim_end_sec"] == 71.0
    assert bounds["max_trim_end_sec"] == 120.0

    ov = ClipOverrides(
        subtitle_preset="clean_karaoke",
        trim_start_sec=8.0,
        trim_end_sec=94.0,
        word_edits=[we],
    )
    adjusted = apply_clip_trim_overrides(multi_spans, ov, source_duration_sec=120.0)
    assert adjusted[0].start == 8.0
    assert adjusted[0].end == 25.0
    assert adjusted[1].start == 40.0 and adjusted[1].end == 50.0
    assert adjusted[2].start == 70.0
    assert adjusted[2].end == 94.0

    with pytest.raises(ValueError):
        apply_clip_trim_overrides(
            multi_spans, ClipOverrides(trim_start_sec=24.5), source_duration_sec=120.0
        )
    with pytest.raises(ValueError):
        apply_clip_trim_overrides(
            multi_spans, ClipOverrides(trim_end_sec=70.5), source_duration_sec=120.0
        )

    assert classify_error("AUDIO_ONLY_NOT_SUPPORTED: no video stream")[0] == "AUDIO_ONLY_NOT_SUPPORTED"
    assert classify_error("Sign in to confirm you're not a bot")[0] == "BOT_BLOCKED"
    assert classify_error("Active livestreams are not supported")[0] == "LIVESTREAM_UNSUPPORTED"
    assert classify_error("random unknown crash")[0] == "INTERNAL_ERROR"


def test_clips_plan_target_max_clips_optional_and_bounded() -> None:
    cand = ClipCandidate(
        clip_id="clip_01",
        title="Valid Clip",
        hook="Hook",
        virality_score=88,
        start=5.0,
        end=25.0,
        segment_ids=["S001"],
    )
    legacy = ClipsPlanArtifact(provider="gemini", model="gemini-flash-latest", clips=[cand])
    assert legacy.target_max_clips is None

    explicit = ClipsPlanArtifact(
        provider="gemini",
        model="gemini-flash-latest",
        target_max_clips=4,
        clips=[cand],
    )
    assert explicit.target_max_clips == 4

    with pytest.raises(ValidationError):
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            target_max_clips=0,
            clips=[cand],
        )

    with pytest.raises(ValidationError):
        ClipsPlanArtifact(
            provider="gemini",
            model="gemini-flash-latest",
            target_max_clips=101,
            clips=[cand],
        )


def test_render_manifest_supports_optional_poster_path() -> None:
    from app.tools.clipper.contracts.schemas import RenderManifestArtifact, RenderedClipItem

    with_poster = RenderManifestArtifact.model_validate(
        {
            "renderer_adapter": "ffmpeg_ass_renderer",
            "outputs": [
                {
                    "clip_id": "clip_01",
                    "subtitle_path": "output/clip_01.ass",
                    "output_path": "output/clip_01.mp4",
                    "poster_path": "output/clip_01.jpg",
                    "duration_sec": 30.0,
                    "file_size_bytes": 1024,
                }
            ],
        }
    )
    assert with_poster.outputs[0].poster_path == "output/clip_01.jpg"

    legacy = RenderManifestArtifact.model_validate(
        {
            "renderer_adapter": "ffmpeg_ass_renderer",
            "outputs": [
                RenderedClipItem(
                    clip_id="clip_02",
                    subtitle_path="output/clip_02.ass",
                    output_path="output/clip_02.mp4",
                    duration_sec=25.0,
                    file_size_bytes=512,
                ).model_dump(exclude={"poster_path"})
            ],
        }
    )
    assert legacy.outputs[0].poster_path is None


def test_map_global_interval_to_clip_spans_edge_cases() -> None:
    single = [ClipSpan(start=10.0, end=20.0, segment_ids=["S001"])]
    # Clamps cleanly to single-span bounds
    assert map_global_interval_to_clip_spans(8.0, 12.5, single) == [(0.0, 2.5)]
    assert map_global_interval_to_clip_spans(17.5, 25.0, single) == [(7.5, 10.0)]
    assert map_global_interval_to_clip_spans(5.0, 25.0, single) == [(0.0, 10.0)]
    # Touching boundary outside span produces nothing
    assert map_global_interval_to_clip_spans(5.0, 10.0, single) == []
    assert map_global_interval_to_clip_spans(20.0, 25.0, single) == []

    jump_spans = [
        ClipSpan(start=10.0, end=20.0, segment_ids=["S001"]),
        ClipSpan(start=35.0, end=45.0, segment_ids=["S003"]),
    ]
    # Ends/starts inside skipped jump-cut gap [20..35]
    assert map_global_interval_to_clip_spans(18.0, 25.0, jump_spans) == [(8.0, 10.0)]
    assert map_global_interval_to_clip_spans(30.0, 38.0, jump_spans) == [(10.0, 13.0)]
    # Touching gap edges or strictly inside gap -> empty
    assert map_global_interval_to_clip_spans(20.0, 35.0, jump_spans) == []
    assert map_global_interval_to_clip_spans(22.0, 30.0, jump_spans) == []
    # Encloses Span 0 entirely -> maps to Span 0's local window
    assert map_global_interval_to_clip_spans(5.0, 22.0, jump_spans) == [(0.0, 10.0)]
    # Crossing jump-cut gap returns separate pieces (not coalesced across gap)
    assert map_global_interval_to_clip_spans(
        18.0, 37.0, jump_spans, coalesce_contiguous=True
    ) == [(8.0, 10.0), (10.0, 12.0)]

    # Contiguous spans merge only when coalesce_contiguous=True
    contiguous = [
        ClipSpan(start=10.0, end=15.0, segment_ids=["S001"]),
        ClipSpan(start=15.0, end=20.0, segment_ids=["S002"]),
    ]
    assert map_global_interval_to_clip_spans(
        13.0, 17.0, contiguous, coalesce_contiguous=False
    ) == [(3.0, 5.0), (5.0, 7.0)]
    assert map_global_interval_to_clip_spans(
        13.0, 17.0, contiguous, coalesce_contiguous=True
    ) == [(3.0, 7.0)]

    # Zero-duration point interval
    assert map_global_interval_to_clip_spans(12.0, 12.0, single, allow_point=False) == []
    assert map_global_interval_to_clip_spans(12.0, 12.0, single, allow_point=True) == [(2.0, 2.05)]
    assert map_global_interval_to_clip_spans(20.0, 20.0, single, allow_point=True) == []
