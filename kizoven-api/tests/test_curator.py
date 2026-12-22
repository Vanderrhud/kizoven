"""Unit tests for Live Block 3 (`curator`): Provider-Neutral Gemini, Dynamic Ranges, Time-Windows, & Jump-Cut `spans`."""

import json
from pathlib import Path

import httpx
import pytest

from app.tools.clipper.blocks.base import BlockContext
from app.tools.clipper.blocks.curator import (
    LiveCuratorAdapter,
    _inspect_duration_compliance,
    build_overlapping_transcript_chunks,
    build_system_prompt,
    compute_dynamic_clip_ranges,
    compute_segment_density_hint,
    format_compact_transcript,
    resolve_clips_from_llm_json,
)
from app.platform.config import Settings
from app.tools.clipper.contracts.schemas import (
    CaptionCue,
    ClipsPlanArtifact,
    CoarseCaptionArtifact,
    HeatmapPeak,
    JobConfig,
    MetaArtifact,
    TranscriptArtifact,
    TranscriptSegment,
    VideoChapter,
    WordTimestamp,
)
from app.platform.storage.workspace import JobWorkspace


def _sample_transcript() -> TranscriptArtifact:
    return TranscriptArtifact(
        provider="deepgram",
        language="ja",
        stage="word_precise",
        segments=[
            TranscriptSegment(
                id="S001",
                start=10.0,
                end=22.5,
                speaker="speaker_0",
                text="Opening statement with strong setup.",
                words=[WordTimestamp(word="Opening", start=10.0, end=10.5, speaker="speaker_0")],
            ),
            TranscriptSegment(
                id="S002",
                start=23.0,
                end=38.4,
                speaker="speaker_1",
                text="Core turning point that hooks viewers immediately.",
                words=[WordTimestamp(word="Core", start=23.0, end=23.6, speaker="speaker_1")],
            ),
            TranscriptSegment(
                id="S003",
                start=38.6,
                end=54.2,
                speaker="speaker_1",
                text="Filler tangent that can be skipped with jump-cut.",
                words=[WordTimestamp(word="Filler", start=38.6, end=39.2, speaker="speaker_1")],
            ),
            TranscriptSegment(
                id="S004",
                start=55.0,
                end=91.0,
                speaker="speaker_0",
                text="Climactic payoff finishing the full story arc.",
                words=[WordTimestamp(word="Climactic", start=55.0, end=55.5, speaker="speaker_0")],
            ),
        ],
    )


def _setup_curator_job(
    tmp_path: Path,
    job_id: str,
    job_config: JobConfig | None = None,
    *,
    duration_sec: float = 180.0,
) -> tuple[JobWorkspace, BlockContext]:
    ws = JobWorkspace(tmp_path, job_id)
    ws.ensure_dirs()
    ws.write_json_artifact("02_transcript.json", _sample_transcript())
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id=job_id,
            source_type="external_url",
            source_uri="https://example.com/watch/demo",
            title="Live Keynote Demo",
            duration_sec=duration_sec,
            ingest_mode="audio_first",
            audio_path="01_audio.mp3",
            caption_path="01_captions.json",
            channel="Demo Channel",
            description_summary="Explaining modern architecture",
            chapters=[VideoChapter(start_time=0.0, end_time=120.0, title="Architecture Overview")],
            heatmap_peaks=[HeatmapPeak(start_time=20.0, end_time=40.0, value=0.94)],
        ),
    )
    ws.write_json_artifact(
        "01_captions.json",
        CoarseCaptionArtifact(
            language="ja",
            segments=[CaptionCue(id="S001", start=10.0, end=22.0, text="Reference caption context")],
        ),
    )
    ctx = BlockContext(
        job_id=job_id,
        source_type="external_url",
        source_uri="https://example.com/watch/demo",
        title="Live Keynote Demo",
        workspace=ws,
        job_config=job_config or JobConfig(),
    )
    return ws, ctx


def _make_client_factory(handler):
    transport = httpx.MockTransport(handler)
    return lambda timeout: httpx.Client(transport=transport, timeout=timeout)


def test_dynamic_clip_ranges_proportional_without_artificial_15_cap() -> None:
    short_opts = compute_dynamic_clip_ranges(180.0, 30.0, 75.0)
    assert short_opts
    assert short_opts[0]["min_clips"] >= 1
    assert short_opts[-1]["max_clips"] <= 5

    # 2-hour video should scale proportionally well beyond old static 15-clip ceiling
    long_opts = compute_dynamic_clip_ranges(7200.0, 30.0, 75.0)
    assert any(o["max_clips"] > 20 for o in long_opts)
    assert all(1 <= o["min_clips"] <= o["max_clips"] <= 100 for o in long_opts)


def test_guiding_prompt_is_language_and_content_agnostic() -> None:
    prompt = build_system_prompt(
        transcript_language="ja",
        angle_preset="education",
        custom_brief="Focus on architecture tradeoffs",
        min_clips=2,
        max_clips=6,
    )
    assert "podcast" not in prompt.lower()
    assert "Cultural context (Indonesian)" not in prompt
    assert "Cultural context (English)" not in prompt
    assert "2 and 6" in prompt
    assert "Focus on architecture tradeoffs" in prompt
    assert "suggested_framing" in prompt
    assert "spans" in prompt


def test_structured_time_windows_for_long_videos_over_40_min() -> None:
    segs = [
        TranscriptSegment(id="S001", start=10.0, end=20.0, speaker="speaker_0", text="Start of show"),
        TranscriptSegment(id="S002", start=1500.0, end=1515.0, speaker="speaker_1", text="Middle climax"),
        TranscriptSegment(id="S003", start=3100.0, end=3120.0, speaker="speaker_0", text="Closing lesson"),
    ]
    tx = TranscriptArtifact(provider="deepgram", language="en", stage="word_precise", segments=segs)
    meta = MetaArtifact(
        job_id="job_long",
        source_type="external_url",
        source_uri="https://example.com/long",
        title="Long Conference",
        duration_sec=3600.0,
        ingest_mode="audio_first",
        chapters=[VideoChapter(start_time=1200.0, end_time=2400.0, title="Q&A Session")],
        heatmap_peaks=[HeatmapPeak(start_time=1490.0, end_time=1520.0, value=0.95)],
    )
    formatted = format_compact_transcript(tx, meta=meta)
    assert "=== TIME WINDOW 1" in formatted
    assert "=== TIME WINDOW 2" in formatted
    assert "=== TIME WINDOW 3" in formatted
    assert "Q&A Session" in formatted
    assert "0.95" in formatted


def test_resolve_multi_span_jump_cut_and_anti_overlap() -> None:
    tx = _sample_transcript()
    raw = {
        "clips": [
            {
                "title": "Jump Cut Highlight",
                "hook": "Core turning point...",
                "virality_score": 94,
                "spans": [
                    {"start_segment_id": "S002", "end_segment_id": "S002"},
                    {"start_segment_id": "S004", "end_segment_id": "S004"},
                ],
                "suggested_framing": "fit_blur",
                "reason": "Skips filler tangent S003",
                "social_caption": "Clean jump-cut!",
                "hashtags": ["#tech", "#clips"],
            },
            {
                "title": "Overlapping Lower Score",
                "hook": "Overlap",
                "virality_score": 80,
                "start_segment_id": "S002",
                "end_segment_id": "S004",
            },
            {
                "title": "Distinct Opening",
                "hook": "Opening",
                "virality_score": 82,
                "start_segment_id": "S001",
                "end_segment_id": "S001",
                "suggested_framing": "single_smart",
            },
        ]
    }
    plan = resolve_clips_from_llm_json(
        raw, tx, provider="gemini", model="gemini-flash-latest", max_clips=5
    )
    assert len(plan.clips) == 2
    top = plan.clips[0]
    assert top.title == "Jump Cut Highlight"
    assert len(top.spans) == 2
    assert top.spans[0].start == 23.0 and top.spans[0].end == 38.4
    assert top.spans[1].start == 55.0 and top.spans[1].end == 91.0
    assert top.segment_ids == ["S002", "S004"]
    assert top.suggested_framing == "fit_blur"
    assert plan.clips[1].title == "Distinct Opening"


def test_gemini_primary_enriches_prompt_with_meta_and_captions(tmp_path: Path) -> None:
    jcfg = JobConfig(
        angle_preset="controversy",
        custom_brief="Highlight bold engineering bets",
        min_clips=1,
        max_clips=3,
    )
    ws, ctx = _setup_curator_job(tmp_path, "job_cur_gemini", job_config=jcfg)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "generativelanguage.googleapis.com"
        assert "gemini-flash-latest:generateContent" in str(request.url)
        assert request.headers["x-goog-api-key"] == "gem_key_456"
        payload = json.loads(request.content)
        user_text = payload["contents"][0]["parts"][0]["text"]
        assert "Live Keynote Demo" in user_text
        assert "Architecture Overview" in user_text
        assert "0.94" in user_text
        assert "Reference caption context" in user_text
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "clips": [
                                                {
                                                    "title": "Architecture Bet",
                                                    "hook": "Core turning point",
                                                    "virality_score": 89,
                                                    "spans": [
                                                        {"start_segment_id": "S002", "end_segment_id": "S004"}
                                                    ],
                                                    "suggested_framing": "single_smart",
                                                    "reason": "High retention peak",
                                                    "social_caption": "Thoughts?",
                                                    "hashtags": ["#engineering"],
                                                }
                                            ]
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
        )

    adapter = LiveCuratorAdapter(
        settings_provider=lambda: Settings(_env_file=None, gemini_api_key="gem_key_456"),
        http_client_factory=_make_client_factory(handler),
    )
    out = adapter.run(ctx)

    assert isinstance(out, ClipsPlanArtifact)
    assert out.provider == "gemini"
    assert out.model == "gemini-flash-latest"
    assert out.clips[0].suggested_framing == "single_smart"
    assert len(out.clips[0].spans) == 1
    assert ws.has_artifact("03_clips_plan.json")


def test_curator_without_gemini_api_key_raises_actionable_error(tmp_path: Path) -> None:
    ws, ctx = _setup_curator_job(tmp_path, "job_cur_nokey")
    adapter = LiveCuratorAdapter(
        settings_provider=lambda: Settings(gemini_api_key="")
    )
    with pytest.raises(RuntimeError) as exc_info:
        adapter.run(ctx)
    assert "GEMINI_API_KEY" in str(exc_info.value)


def test_gemini_transient_503_retries_and_falls_back_to_flash_lite(tmp_path: Path) -> None:
    ws, ctx = _setup_curator_job(tmp_path, "job_cur_503")
    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "gemini-flash-latest:generateContent" in url:
            seen_models.append("gemini-flash-latest")
            return httpx.Response(503, json={"error": {"code": 503, "message": "High demand"}})
        seen_models.append("gemini-flash-lite-latest")
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "clips": [
                                                {
                                                    "title": "Resilient Highlight",
                                                    "hook": "Hook",
                                                    "virality_score": 88,
                                                    "spans": [
                                                        {"start_segment_id": "S002", "end_segment_id": "S004"}
                                                    ],
                                                }
                                            ]
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
        )

    adapter = LiveCuratorAdapter(
        settings_provider=lambda: Settings(_env_file=None, gemini_api_key="gem_key_456"),
        http_client_factory=_make_client_factory(handler),
        sleep_fn=lambda _sec: None,
    )
    out = adapter.run(ctx)
    assert seen_models == [
        "gemini-flash-latest",
        "gemini-flash-latest",
        "gemini-flash-lite-latest",
    ]
    assert out.provider == "gemini"
    assert out.model == "gemini-flash-lite-latest"
    assert len(out.clips) == 1


def test_resolve_clips_filters_accidental_micro_clips_under_5s() -> None:
    tx = TranscriptArtifact(
        provider="deepgram_whisper",
        language="en",
        stage="word_precise",
        segments=[
            TranscriptSegment(id="S001", start=10.0, end=11.6, text="Short micro word"),
            TranscriptSegment(id="S002", start=30.0, end=58.0, text="Full engaging chorus highlight"),
        ],
    )
    raw = {
        "clips": [
            {"title": "Micro Clip", "hook": "Short", "virality_score": 95, "spans": [{"start_segment_id": "S001", "end_segment_id": "S001"}]},
            {"title": "Real Clip", "hook": "Chorus", "virality_score": 88, "spans": [{"start_segment_id": "S002", "end_segment_id": "S002"}]},
        ]
    }
    plan = resolve_clips_from_llm_json(
        raw, tx, provider="gemini", model="gemini-flash-latest", max_clips=3, min_clip_sec=20.0
    )
    assert [c.title for c in plan.clips] == ["Real Clip"]


def test_curator_reserve_pool_and_1span_prompt(tmp_path: Path) -> None:
    segs = [
        TranscriptSegment(id=f"S{i:03d}", start=float((i - 1) * 40), end=float(i * 40 - 2), text=f"Story {i}")
        for i in range(1, 7)
    ]
    tx = TranscriptArtifact(provider="deepgram", language="en", stage="word_precise", segments=segs)
    ws = JobWorkspace(tmp_path, "job_cur_reserve")
    ws.ensure_dirs()
    ws.write_json_artifact("02_transcript.json", tx)
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_cur_reserve",
            source_type="external_url",
            source_uri="https://example.com/watch/res",
            title="Reserve Demo",
            duration_sec=400.0,
            ingest_mode="audio_first",
        ),
    )
    ctx = BlockContext(
        job_id="job_cur_reserve",
        source_type="external_url",
        source_uri="https://example.com/watch/res",
        title="Reserve Demo",
        workspace=ws,
        job_config=JobConfig(min_clips=1, max_clips=2),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        sys_txt = payload["systemInstruction"]["parts"][0]["text"]
        assert "1` span per clip" in sys_txt
        assert "4 total" in sys_txt
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "clips": [
                                                {
                                                    "title": f"Clip {i}",
                                                    "hook": f"Hook {i}",
                                                    "virality_score": 95 - i * 3,
                                                    "spans": [{"start_segment_id": f"S{i:03d}", "end_segment_id": f"S{i:03d}"}],
                                                }
                                                for i in range(1, 6)
                                            ]
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
        )

    adapter = LiveCuratorAdapter(
        settings_provider=lambda: Settings(_env_file=None, gemini_api_key="gem_key_456"),
        http_client_factory=_make_client_factory(handler),
    )
    out = adapter.run(ctx)
    assert out.target_max_clips == 2
    assert len(out.clips) == 4  # 2 primary + 2 reserve


def test_resolve_clips_hard_ceiling_and_segment_boundary_trim() -> None:
    tx = TranscriptArtifact(
        provider="deepgram",
        language="en",
        stage="word_precise",
        segments=[
            # 81.0s complete arc -> preserved within 90.0s hard_ceiling
            TranscriptSegment(id="S001", start=0.0, end=40.0, text="Arc part 1"),
            TranscriptSegment(id="S002", start=40.0, end=81.0, text="Arc part 2"),
            # 145.0s oversized arc -> trimmed cleanly backward to S003..S004 (85.0s)
            TranscriptSegment(id="S003", start=100.0, end=140.0, text="Long 1"),
            TranscriptSegment(id="S004", start=140.0, end=185.0, text="Long 2"),
            TranscriptSegment(id="S005", start=185.0, end=245.0, text="Long 3 tail"),
            # S006 (15s) + S007 (95s) -> trimmed to S006 (15s < 24s min_acceptable) -> rejected
            TranscriptSegment(id="S006", start=300.0, end=315.0, text="Too short start"),
            TranscriptSegment(id="S007", start=315.0, end=410.0, text="Huge tail"),
        ],
    )
    raw = {
        "clips": [
            {
                "title": "Story 81s",
                "hook": "H1",
                "virality_score": 92,
                "spans": [{"start_segment_id": "S001", "end_segment_id": "S002"}],
            },
            {
                "title": "Oversized 145s",
                "hook": "H2",
                "virality_score": 88,
                "spans": [{"start_segment_id": "S003", "end_segment_id": "S005"}],
            },
            {
                "title": "Rejected After Trim",
                "hook": "H3",
                "virality_score": 85,
                "spans": [{"start_segment_id": "S006", "end_segment_id": "S007"}],
            },
        ]
    }
    plan = resolve_clips_from_llm_json(
        raw,
        tx,
        provider="gemini",
        model="gemini-flash-lite-latest",
        max_clips=5,
        min_clip_sec=30.0,
        max_clip_sec=75.0,
        target_max_clips=3,
    )
    assert plan.target_max_clips == 3
    assert [c.title for c in plan.clips] == ["Story 81s", "Oversized 145s"]
    assert plan.clips[0].end - plan.clips[0].start == 81.0
    assert plan.clips[1].segment_ids == ["S003", "S004"]
    assert plan.clips[1].end - plan.clips[1].start == 85.0


def test_resolve_clips_all_rejected_safe_clamp_fallback() -> None:
    tx = TranscriptArtifact(
        provider="deepgram",
        language="en",
        stage="word_precise",
        segments=[
            TranscriptSegment(
                id="S001",
                start=10.0,
                end=130.0,
                text="Single long monologue segment",
                words=[
                    WordTimestamp(word="Inside", start=10.0, end=79.5),
                    WordTimestamp(word="Beyond", start=80.0, end=85.0),
                ],
            )
        ],
    )
    raw = {
        "clips": [
            {
                "title": "Single Huge Segment",
                "hook": "Monologue",
                "virality_score": 90,
                "spans": [{"start_segment_id": "S001", "end_segment_id": "S001"}],
            }
        ]
    }
    plan = resolve_clips_from_llm_json(
        raw,
        tx,
        provider="gemini",
        model="gemini-flash-lite-latest",
        max_clips=3,
        min_clip_sec=30.0,
        max_clip_sec=60.0,  # hard_ceiling = 72.0 -> 10.0 + 72.0 = 82.0
    )
    assert len(plan.clips) == 1
    assert plan.clips[0].start == 10.0
    assert plan.clips[0].end == 79.5
    assert plan.clips[0].end - plan.clips[0].start <= 72.0


def test_resolve_clips_multi_span_normalization_and_short_1span_exemption() -> None:
    tx = TranscriptArtifact(
        provider="deepgram",
        language="en",
        stage="word_precise",
        segments=[
            TranscriptSegment(id="S001", start=0.0, end=42.0, text="Strong core"),
            TranscriptSegment(id="S002", start=60.0, end=64.0, text="Tiny 4s tag"),
            TranscriptSegment(id="S003", start=100.0, end=120.0, text="Span A 20s"),
            TranscriptSegment(id="S004", start=130.0, end=150.0, text="Span B 20s"),
            TranscriptSegment(id="S005", start=160.0, end=180.0, text="Span C 20s"),
            TranscriptSegment(id="S006", start=200.0, end=207.5, text="Short 7.5s punch"),
        ],
    )
    raw = {
        "clips": [
            {
                "title": "Micro Span Dropped",
                "hook": "H1",
                "virality_score": 93,
                "spans": [
                    {"start_segment_id": "S001", "end_segment_id": "S001"},
                    {"start_segment_id": "S002", "end_segment_id": "S002"},
                ],
            },
            {
                "title": "Three Spans Capped",
                "hook": "H2",
                "virality_score": 90,
                "spans": [
                    {"start_segment_id": "S003", "end_segment_id": "S003"},
                    {"start_segment_id": "S004", "end_segment_id": "S004"},
                    {"start_segment_id": "S005", "end_segment_id": "S005"},
                ],
            },
            {
                "title": "Short 1-Span Valid",
                "hook": "H3",
                "virality_score": 85,
                "spans": [{"start_segment_id": "S006", "end_segment_id": "S006"}],
            },
        ]
    }
    plan = resolve_clips_from_llm_json(
        raw,
        tx,
        provider="gemini",
        model="gemini-flash-latest",
        max_clips=5,
        min_clip_sec=5.0,
        max_clip_sec=75.0,
    )
    assert len(plan.clips) == 3
    assert len(plan.clips[0].spans) == 1
    assert plan.clips[0].segment_ids == ["S001"]
    assert len(plan.clips[1].spans) == 2
    assert plan.clips[1].segment_ids == ["S003", "S004"]
    assert len(plan.clips[2].spans) == 1
    assert plan.clips[2].end - plan.clips[2].start == 7.5


def test_prompt_and_density_hint_reflect_fast_vs_slow_transcript_pacing() -> None:
    fast_segs = [
        TranscriptSegment(
            id=f"S{i:03d}",
            start=round((i - 1) * 1.6, 2),
            end=round(i * 1.6, 2),
            text=f"Quick line {i}",
        )
        for i in range(1, 31)
    ]
    slow_segs = [
        TranscriptSegment(
            id=f"S{i:03d}",
            start=float((i - 1) * 12),
            end=float(i * 12),
            text=f"Long monologue block {i}",
        )
        for i in range(1, 11)
    ]
    fast_tx = TranscriptArtifact(provider="deepgram", language="en", stage="word_precise", segments=fast_segs)
    slow_tx = TranscriptArtifact(provider="deepgram", language="en", stage="word_precise", segments=slow_segs)

    fast_hint = compute_segment_density_hint(fast_tx, 30.0, 75.0)
    slow_hint = compute_segment_density_hint(slow_tx, 30.0, 75.0)
    assert "~1.6s" in fast_hint
    assert "19–47 consecutive segments" in fast_hint
    assert "~12.0s" in slow_hint
    assert "3–6 consecutive segments" in slow_hint

    prompt = build_system_prompt(min_clip_sec=30.0, max_clip_sec=75.0, min_clips=2, max_clips=3)
    assert "end_sec - start_sec" in prompt
    assert '"end_segment_id": "S003"' not in prompt
    assert '"end_segment_id": "S018"' in prompt


def test_resolve_clips_all_short_candidates_preserve_multiple_non_overlapping_clips() -> None:
    segs = [
        TranscriptSegment(id="S001", start=0.0, end=15.0, text="Clip A 15s"),
        TranscriptSegment(id="S002", start=20.0, end=34.0, text="Clip B 14s"),
        TranscriptSegment(id="S003", start=40.0, end=56.0, text="Clip C 16s"),
        TranscriptSegment(id="S004", start=60.0, end=72.0, text="Clip D 12s"),
        TranscriptSegment(id="S005", start=80.0, end=82.5, text="Micro 2.5s"),
    ]
    tx = TranscriptArtifact(provider="deepgram", language="en", stage="word_precise", segments=segs)
    raw = {
        "clips": [
            {"title": "Micro", "hook": "M", "virality_score": 99, "spans": [{"start_segment_id": "S005", "end_segment_id": "S005"}]},
            {"title": "Clip C", "hook": "C", "virality_score": 92, "spans": [{"start_segment_id": "S003", "end_segment_id": "S003"}]},
            {"title": "Clip A", "hook": "A", "virality_score": 90, "spans": [{"start_segment_id": "S001", "end_segment_id": "S001"}]},
            {"title": "Clip B", "hook": "B", "virality_score": 88, "spans": [{"start_segment_id": "S002", "end_segment_id": "S002"}]},
            {"title": "Clip D", "hook": "D", "virality_score": 85, "spans": [{"start_segment_id": "S004", "end_segment_id": "S004"}]},
        ]
    }
    plan = resolve_clips_from_llm_json(
        raw,
        tx,
        provider="gemini",
        model="gemini-flash-lite-latest",
        max_clips=5,
        min_clip_sec=30.0,
        max_clip_sec=75.0,
        min_clips=2,
        target_max_clips=3,
    )
    assert [c.title for c in plan.clips] == ["Clip C", "Clip A", "Clip B"]
    assert "Micro" not in [c.title for c in plan.clips]


def test_resolve_clips_mixed_short_and_valid_tops_up_to_min_clips() -> None:
    segs = [
        TranscriptSegment(id="S001", start=0.0, end=40.0, text="Strict 40s arc"),
        TranscriptSegment(id="S002", start=50.0, end=68.0, text="Short 18s arc"),
        TranscriptSegment(id="S003", start=80.0, end=96.0, text="Short 16s arc"),
        TranscriptSegment(id="S004", start=110.0, end=112.0, text="Micro 2s"),
    ]
    tx = TranscriptArtifact(provider="deepgram", language="en", stage="word_precise", segments=segs)
    raw = {
        "clips": [
            {"title": "Strict 40s", "hook": "S", "virality_score": 89, "spans": [{"start_segment_id": "S001", "end_segment_id": "S001"}]},
            {"title": "Micro 2s", "hook": "M", "virality_score": 98, "spans": [{"start_segment_id": "S004", "end_segment_id": "S004"}]},
            {"title": "Short 18s", "hook": "H1", "virality_score": 91, "spans": [{"start_segment_id": "S002", "end_segment_id": "S002"}]},
            {"title": "Short 16s", "hook": "H2", "virality_score": 84, "spans": [{"start_segment_id": "S003", "end_segment_id": "S003"}]},
        ]
    }
    plan = resolve_clips_from_llm_json(
        raw,
        tx,
        provider="gemini",
        model="gemini-flash-latest",
        max_clips=5,
        min_clip_sec=30.0,
        max_clip_sec=75.0,
        min_clips=2,
        target_max_clips=3,
    )
    assert [c.title for c in plan.clips] == ["Strict 40s", "Short 18s"]


def test_curator_triggers_single_repair_retry_when_initial_clips_too_short(tmp_path: Path) -> None:
    # The short picks already close a sentence, so alignment leaves them for repair.
    segs = [
        TranscriptSegment(id="S001", start=0.0, end=15.0, text="Fast 1."),
        TranscriptSegment(id="S002", start=15.0, end=42.0, text="Arc 1 tail"),
        TranscriptSegment(id="S003", start=50.0, end=66.0, text="Fast 2."),
        TranscriptSegment(id="S004", start=66.0, end=95.0, text="Arc 2 tail"),
        TranscriptSegment(id="S005", start=110.0, end=124.0, text="Fast 3."),
        TranscriptSegment(id="S006", start=124.0, end=158.0, text="Arc 3 tail"),
    ]
    tx = TranscriptArtifact(provider="deepgram", language="en", stage="word_precise", segments=segs)
    ws = JobWorkspace(tmp_path, "job_cur_repair")
    ws.ensure_dirs()
    ws.write_json_artifact("02_transcript.json", tx)
    ctx = BlockContext(
        job_id="job_cur_repair",
        source_type="external_url",
        source_uri="https://example.com/repair",
        title="Fast Dialogue",
        workspace=ws,
        min_clip_sec=30.0,
        max_clip_sec=75.0,
        job_config=JobConfig(min_clips=2, max_clips=3, min_clip_sec=30.0, max_clip_sec=75.0),
    )

    prompts_seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        prompts_seen.append(payload["contents"][0]["parts"][0]["text"])
        if len(prompts_seen) == 1:
            clips = [
                {"title": "Too Short 1", "hook": "H1", "virality_score": 90, "spans": [{"start_segment_id": "S001", "end_segment_id": "S001"}]},
                {"title": "Too Short 2", "hook": "H2", "virality_score": 88, "spans": [{"start_segment_id": "S003", "end_segment_id": "S003"}]},
                {"title": "Too Short 3", "hook": "H3", "virality_score": 86, "spans": [{"start_segment_id": "S005", "end_segment_id": "S005"}]},
            ]
        else:
            clips = [
                {"title": "Repaired 1", "hook": "H1", "virality_score": 92, "spans": [{"start_segment_id": "S001", "end_segment_id": "S002"}]},
                {"title": "Repaired 2", "hook": "H2", "virality_score": 90, "spans": [{"start_segment_id": "S003", "end_segment_id": "S004"}]},
                {"title": "Repaired 3", "hook": "H3", "virality_score": 87, "spans": [{"start_segment_id": "S005", "end_segment_id": "S006"}]},
            ]
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": json.dumps({"clips": clips})}]}}]},
        )

    adapter = LiveCuratorAdapter(
        settings_provider=lambda: Settings(_env_file=None, gemini_api_key="gem_key_456"),
        http_client_factory=_make_client_factory(handler),
    )
    out = adapter.run(ctx)
    assert len(prompts_seen) == 2
    assert "Transcript pacing note:" in prompts_seen[0]
    assert "DURATION CORRECTION REQUIRED" in prompts_seen[1]
    assert "15.0s" in prompts_seen[1]
    assert [c.title for c in out.clips] == ["Repaired 1", "Repaired 2", "Repaired 3"]
    assert all((c.end - c.start) >= 30.0 for c in out.clips)


def test_curator_repair_retry_error_degrades_gracefully_to_initial_multi_clip_plan(
    tmp_path: Path,
) -> None:
    segs = [
        TranscriptSegment(id="S001", start=0.0, end=15.0, text="Fast 1"),
        TranscriptSegment(id="S002", start=20.0, end=35.0, text="Fast 2"),
        TranscriptSegment(id="S003", start=40.0, end=55.0, text="Fast 3"),
    ]
    tx = TranscriptArtifact(provider="deepgram", language="en", stage="word_precise", segments=segs)
    ws = JobWorkspace(tmp_path, "job_cur_repair_err")
    ws.ensure_dirs()
    ws.write_json_artifact("02_transcript.json", tx)
    ctx = BlockContext(
        job_id="job_cur_repair_err",
        source_type="external_url",
        source_uri="https://example.com/repair_err",
        title="Fast Dialogue Err",
        workspace=ws,
        min_clip_sec=30.0,
        max_clip_sec=75.0,
        job_config=JobConfig(min_clips=2, max_clips=3, min_clip_sec=30.0, max_clip_sec=75.0),
    )

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "clips": [
                                                    {"title": "Short A", "hook": "A", "virality_score": 92, "spans": [{"start_segment_id": "S001", "end_segment_id": "S001"}]},
                                                    {"title": "Short B", "hook": "B", "virality_score": 90, "spans": [{"start_segment_id": "S002", "end_segment_id": "S002"}]},
                                                    {"title": "Short C", "hook": "C", "virality_score": 88, "spans": [{"start_segment_id": "S003", "end_segment_id": "S003"}]},
                                                ]
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                },
            )
        return httpx.Response(400, json={"error": {"code": 400, "message": "Invalid repair payload"}})

    adapter = LiveCuratorAdapter(
        settings_provider=lambda: Settings(_env_file=None, gemini_api_key="gem_key_456"),
        http_client_factory=_make_client_factory(handler),
        sleep_fn=lambda _sec: None,
    )
    out = adapter.run(ctx)
    assert calls == 2
    assert [c.title for c in out.clips] == ["Short A", "Short B", "Short C"]


def test_curator_supports_openai_compat_provider_and_sticky_failover_on_repair(
    tmp_path: Path,
) -> None:
    segs = [
        TranscriptSegment(id="S001", start=0.0, end=15.0, text="Fast intro."),
        TranscriptSegment(id="S002", start=15.0, end=45.0, text="Complete story 1"),
        TranscriptSegment(id="S003", start=55.0, end=95.0, text="Complete story 2"),
    ]
    tx = TranscriptArtifact(provider="deepgram", language="en", stage="word_precise", segments=segs)
    ws = JobWorkspace(tmp_path, "job_cur_sticky")
    ws.ensure_dirs()
    ws.write_json_artifact("02_transcript.json", tx)
    ctx = BlockContext(
        job_id="job_cur_sticky",
        source_type="external_url",
        source_uri="https://example.com/sticky",
        title="Sticky Failover Test",
        workspace=ws,
        min_clip_sec=30.0,
        max_clip_sec=75.0,
        job_config=JobConfig(min_clips=2, max_clips=3, min_clip_sec=30.0, max_clip_sec=75.0),
    )

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if "gemini-flash-latest:generateContent" in url:
            raise httpx.ReadTimeout("gemini primary hung", request=request)
        if len(calls) == 2:
            clips = [
                {"title": "Short First", "hook": "H", "virality_score": 88, "spans": [{"start_segment_id": "S001", "end_segment_id": "S001"}]}
            ]
        else:
            clips = [
                {"title": "Compat Clip 1", "hook": "H1", "virality_score": 93, "spans": [{"start_segment_id": "S001", "end_segment_id": "S002"}]},
                {"title": "Compat Clip 2", "hook": "H2", "virality_score": 89, "spans": [{"start_segment_id": "S003", "end_segment_id": "S003"}]},
            ]
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps({"clips": clips})}}]},
        )

    cfg = Settings(
        _env_file=None,
        gemini_api_key="gem_key",
        openai_compat_api_key="oa_key",
        openai_compat_base_url="https://api.example.com/v1",
        curator_llm_chain="gemini:gemini-flash-latest,openai_compat:gpt-4o-mini",
        curator_attempt_timeout_sec=20.0,
    )
    adapter = LiveCuratorAdapter(
        settings_provider=lambda: cfg,
        http_client_factory=_make_client_factory(handler),
        sleep_fn=lambda _sec: None,
    )
    out = adapter.run(ctx)

    # Call 1: gemini timeout -> Call 2: openai_compat (short) -> Call 3: repair goes straight to openai_compat!
    assert len(calls) == 3
    assert "gemini-flash-latest" in calls[0]
    assert calls[1].endswith("/chat/completions")
    assert calls[2].endswith("/chat/completions")
    assert out.provider == "openai_compat"
    assert out.model == "gpt-4o-mini"
    assert [c.title for c in out.clips] == ["Compat Clip 1", "Compat Clip 2"]


def test_anti_overlap_uses_actual_span_unions_instead_of_outer_envelopes() -> None:
    tx = TranscriptArtifact(
        provider="deepgram",
        language="en",
        stage="word_precise",
        segments=[
            TranscriptSegment(id="S001", start=0.0, end=20.0, text="Part 1 (20s)"),
            TranscriptSegment(id="S002", start=30.0, end=70.0, text="Middle gap clip (40s)"),
            TranscriptSegment(id="S003", start=100.0, end=120.0, text="Part 2 (20s)"),
            TranscriptSegment(id="S004", start=180.0, end=200.0, text="Tail span (20s)"),
            TranscriptSegment(id="S005", start=220.0, end=240.0, text="Combined A (20s)"),
            TranscriptSegment(id="S006", start=250.0, end=270.0, text="Combined B (20s)"),
            TranscriptSegment(id="S007", start=210.0, end=270.0, text="Overlaps A+B (60s)"),
        ],
    )
    # Use segments 1..4 for cases 1 & 2, and separate non-overlapping test for combined union
    raw = {
        "clips": [
            # Accepted jump-cut clip: [0..20] + [100..120], outer envelope 0..120
            {
                "title": "Jump Cut Winner",
                "hook": "H1",
                "virality_score": 95,
                "spans": [
                    {"start_segment_id": "S001", "end_segment_id": "S001"},
                    {"start_segment_id": "S003", "end_segment_id": "S003"},
                ],
            },
            # Disjoint candidate inside skipped gap [30..70]: 0% real span overlap -> MUST be kept!
            {
                "title": "Inside Skipped Gap",
                "hook": "H2",
                "virality_score": 90,
                "spans": [{"start_segment_id": "S002", "end_segment_id": "S002"}],
            },
            # Multi-span candidate [0..20] + [180..200]: actual duration 40s, overlaps 20s (50% > 25%) -> MUST be dropped!
            # (Outer envelope 0..200 would have underestimated overlap as 20/200 = 10% <= 25%)
            {
                "title": "High Overlap Multi-Span",
                "hook": "H3",
                "virality_score": 85,
                "spans": [
                    {"start_segment_id": "S001", "end_segment_id": "S001"},
                    {"start_segment_id": "S004", "end_segment_id": "S004"},
                ],
            },
        ]
    }
    plan = resolve_clips_from_llm_json(
        raw, tx, provider="gemini", model="gemini-flash-latest", max_clips=5, min_clip_sec=30.0, max_clip_sec=75.0
    )
    assert [c.title for c in plan.clips] == ["Jump Cut Winner", "Inside Skipped Gap"]

    # Case 3: Candidate overlapping <= 25% of each accepted clip individually, but > 25% against their union
    tx_union = TranscriptArtifact(
        provider="deepgram",
        language="en",
        stage="word_precise",
        segments=[
            TranscriptSegment(id="S001", start=0.0, end=30.0, text="Clip A (0..30)"),
            TranscriptSegment(id="S002", start=40.0, end=70.0, text="Clip B (40..70)"),
            TranscriptSegment(id="S003", start=20.0, end=50.0, text="Bridge (20..50)"),
        ],
    )
    raw_union = {
        "clips": [
            {"title": "Clip A", "hook": "A", "virality_score": 95, "spans": [{"start_segment_id": "S001", "end_segment_id": "S001"}]},
            {"title": "Clip B", "hook": "B", "virality_score": 92, "spans": [{"start_segment_id": "S002", "end_segment_id": "S002"}]},
            # Overlaps 10s with A (33%)... wait: make bridge 50s (15..65) so 15/50=30% each; wait even tighter:
            # Make Clip A 0..30, Clip B 70..100, Bridge 20..80 (60s): overlaps 10s with A (16.7%) and 10s with B (16.7%), union = 20/60 = 33.3% > 25%!
        ]
    }
    tx_union2 = TranscriptArtifact(
        provider="deepgram",
        language="en",
        stage="word_precise",
        segments=[
            TranscriptSegment(id="S001", start=0.0, end=30.0, text="Clip A (0..30)"),
            TranscriptSegment(id="S002", start=70.0, end=100.0, text="Clip B (70..100)"),
            TranscriptSegment(id="S003", start=20.0, end=80.0, text="Bridge (20..80)"),
        ],
    )
    raw_union2 = {
        "clips": [
            {"title": "Clip A", "hook": "A", "virality_score": 95, "spans": [{"start_segment_id": "S001", "end_segment_id": "S001"}]},
            {"title": "Clip B", "hook": "B", "virality_score": 92, "spans": [{"start_segment_id": "S002", "end_segment_id": "S002"}]},
            {"title": "Bridge", "hook": "Br", "virality_score": 88, "spans": [{"start_segment_id": "S003", "end_segment_id": "S003"}]},
        ]
    }
    plan_union = resolve_clips_from_llm_json(
        raw_union2, tx_union2, provider="gemini", model="gemini-flash-latest", max_clips=5, min_clip_sec=30.0, max_clip_sec=75.0
    )
    assert [c.title for c in plan_union.clips] == ["Clip A", "Clip B"]


def test_overlapping_and_duplicate_candidate_spans_merge_before_duration_checks() -> None:
    tx = TranscriptArtifact(
        provider="deepgram",
        language="en",
        stage="word_precise",
        segments=[
            TranscriptSegment(id="S001", start=0.0, end=18.0, text="Short segment 1 (18s)"),
            TranscriptSegment(id="S002", start=12.0, end=28.0, text="Overlapping segment 2 (12..28)"),
            TranscriptSegment(id="S003", start=28.0, end=42.0, text="Adjacent segment 3 (28..42)"),
            TranscriptSegment(id="S004", start=80.0, end=95.0, text="Disjoint segment 4 (80..95)"),
        ],
    )
    # 1. Duplicate short span [S001] + [S001] (18s each) MUST merge into single 18s span -> fails strict 24s floor
    raw_dup = {
        "clips": [
            {
                "title": "Duplicate Short",
                "hook": "Dup",
                "virality_score": 94,
                "spans": [
                    {"start_segment_id": "S001", "end_segment_id": "S001"},
                    {"start_segment_id": "S001", "end_segment_id": "S001"},
                ],
            }
        ]
    }
    strict_count, short_summaries = _inspect_duration_compliance(
        raw_dup, tx, min_clip_sec=30.0, max_clip_sec=75.0
    )
    assert strict_count == 0
    assert len(short_summaries) == 1
    assert "18.0s" in short_summaries[0]

    plan_dup = resolve_clips_from_llm_json(
        raw_dup, tx, provider="gemini", model="gemini-flash-latest", max_clips=3, min_clip_sec=30.0, max_clip_sec=75.0
    )
    assert len(plan_dup.clips[0].spans) == 1
    assert plan_dup.clips[0].spans[0].start == 0.0
    assert plan_dup.clips[0].spans[0].end == 18.0

    # 2. Overlapping spans [S001..S002] + [S002..S003] + disjoint [S004]:
    #    [S001..S002] (0..28) and [S002..S003] (12..42) merge to 0..42 (42s),
    #    and disjoint [S004] (15s) survives MAX_SPANS_PER_CLIP=2!
    raw_overlap = {
        "clips": [
            {
                "title": "Merged + Disjoint",
                "hook": "Merged",
                "virality_score": 91,
                "spans": [
                    {"start_segment_id": "S001", "end_segment_id": "S002"},
                    {"start_segment_id": "S002", "end_segment_id": "S003"},
                    {"start_segment_id": "S004", "end_segment_id": "S004"},
                ],
            }
        ]
    }
    plan_overlap = resolve_clips_from_llm_json(
        raw_overlap, tx, provider="gemini", model="gemini-flash-latest", max_clips=3, min_clip_sec=30.0, max_clip_sec=75.0
    )
    clip = plan_overlap.clips[0]
    assert len(clip.spans) == 2
    assert clip.spans[0].start == 0.0 and clip.spans[0].end == 42.0
    assert clip.spans[0].segment_ids == ["S001", "S002", "S003"]
    assert clip.spans[1].start == 80.0 and clip.spans[1].end == 95.0
    assert clip.spans[1].segment_ids == ["S004"]


def test_curator_dynamic_clip_range_survives_job_config_model_dump_roundtrip(
    tmp_path: Path,
) -> None:
    from app.tools.clipper.blocks.curator import default_dynamic_clip_range

    # 1. Default JobConfig round-tripped via model_dump() (simulating DB JSONB reload)
    #    has explicit_clip_range=False -> MUST scale dynamically with duration_sec=3600s!
    default_reloaded = JobConfig.model_validate(JobConfig().model_dump())
    assert default_reloaded.explicit_clip_range is False
    expected_min, expected_max = default_dynamic_clip_range(3600.0, 30.0, 75.0)
    assert expected_max > 5

    ws_dyn, ctx_dyn = _setup_curator_job(
        tmp_path,
        "job_cur_dyn_reload",
        job_config=default_reloaded,
        duration_sec=3600.0,
    )
    seen_prompts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen_prompts.append(payload["contents"][0]["parts"][0]["text"])
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "clips": [
                                                {
                                                    "title": "Dynamic Highlight",
                                                    "hook": "Hook",
                                                    "virality_score": 90,
                                                    "spans": [
                                                        {
                                                            "start_segment_id": "S002",
                                                            "end_segment_id": "S004",
                                                        }
                                                    ],
                                                }
                                            ]
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
        )

    adapter = LiveCuratorAdapter(
        settings_provider=lambda: Settings(_env_file=None, gemini_api_key="gem_key_456"),
        http_client_factory=_make_client_factory(handler),
    )
    plan_dyn = adapter.run(ctx_dyn)
    assert plan_dyn.target_max_clips == expected_max
    assert f"between {expected_min} and {expected_max}" in seen_prompts[0]

    # 2. Explicit min_clips/max_clips round-tripped via model_dump() keeps explicit_clip_range=True
    explicit_reloaded = JobConfig.model_validate(
        JobConfig(min_clips=2, max_clips=3).model_dump()
    )
    assert explicit_reloaded.explicit_clip_range is True
    seen_prompts.clear()
    ws_exp, ctx_exp = _setup_curator_job(
        tmp_path,
        "job_cur_exp_reload",
        job_config=explicit_reloaded,
        duration_sec=3600.0,
    )
    plan_exp = adapter.run(ctx_exp)
    assert plan_exp.target_max_clips == 3
    assert "between 2 and 3" in seen_prompts[0]


def _chunk_sections(prompt: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: list[str] = []
    for line in prompt.splitlines():
        for section in ("LEADING NEIGHBOR CONTEXT", "PRIMARY CHUNK", "TRAILING NEIGHBOR CONTEXT"):
            if line.startswith(f"=== {section} "):
                current = sections.setdefault(section, [])
                break
        if line.startswith("[S"):
            current.append(line)
    return sections


def test_transcript_chunks_bound_overlap_and_use_only_adjacent_segments() -> None:
    segments = [
        TranscriptSegment(id=f"S{idx:03}", start=idx * 2, end=idx * 2 + 1, text="Cerita continues.")
        for idx in range(1, 61)
    ]
    assert build_overlapping_transcript_chunks(
        [], max_chunk_chars=900, overlap_sec=3, overlap_max_chars=900
    ) == []
    for overlap_sec in (3, 60):
        chunks = build_overlapping_transcript_chunks(
            segments, max_chunk_chars=900, overlap_sec=overlap_sec, overlap_max_chars=900,
        )
        sections = [_chunk_sections(chunk) for chunk in chunks]
        assert len(chunks) >= 3
        assert all(len(chunk) <= 900 for chunk in chunks)
        assert [
            row.split("]")[0][1:] for part in sections for row in part["PRIMARY CHUNK"]
        ] == [segment.id for segment in segments]
        assert "LEADING NEIGHBOR CONTEXT" not in sections[0]
        assert "TRAILING NEIGHBOR CONTEXT" not in sections[-1]
        for previous, current, following in zip(sections, sections[1:], sections[2:]):
            leading = current["LEADING NEIGHBOR CONTEXT"]
            trailing = current["TRAILING NEIGHBOR CONTEXT"]
            assert leading == previous["PRIMARY CHUNK"][-len(leading):]
            assert trailing == following["PRIMARY CHUNK"][:len(trailing)]
            assert sum(len(row) + 1 for row in leading + trailing) <= 180
            if overlap_sec == 3:
                assert len(leading) == len(trailing) == 1


@pytest.mark.parametrize("budget", [0, 1, 32, 80, 200])
def test_transcript_chunks_advance_past_oversized_segments(budget: int) -> None:
    segments = [
        TranscriptSegment(id=f"S{idx:03}", start=idx * 2, end=idx * 2 + 1, text="x" * 5000)
        for idx in range(1, 4)
    ]
    chunks = build_overlapping_transcript_chunks(
        segments, max_chunk_chars=budget, overlap_sec=60, overlap_max_chars=500,
    )
    assert len(chunks) == len(segments)
    assert all(len(chunk) <= budget for chunk in chunks)
    if budget >= 6:
        assert all(f"[{segment.id}]" in chunk for segment, chunk in zip(segments, chunks))


def test_curator_fallback_resolves_seam_crossing_pick_once() -> None:
    segments = [
        TranscriptSegment(
            id=f"S{idx:03}", start=idx * 6, end=idx * 6 + 5,
            text=f"Bagian {idx} " + "still part of this story " * 3 + "done.",
        )
        for idx in range(1, 41)
    ]
    transcript = TranscriptArtifact(
        provider="deepgram", language="id", stage="word_precise", segments=segments,
    )
    prompts: list[str] = []
    seam_ids: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        prompt = json.loads(request.content)["contents"][0]["parts"][0]["text"]
        prompts.append(prompt)
        chunks = _chunk_sections(prompt)
        primary = chunks["PRIMARY CHUNK"]
        clips = []
        if len(prompts) == 1:
            seam_ids.extend(
                row.split("]")[0][1:]
                for row in (primary[-1], chunks["TRAILING NEIGHBOR CONTEXT"][0])
            )
        if len(prompts) == 2:
            assert chunks["LEADING NEIGHBOR CONTEXT"][-1].startswith(f"[{seam_ids[0]}]")
            assert primary[0].startswith(f"[{seam_ids[1]}]")
        if len(prompts) <= 2:
            clips.append({
                "title": f"Seam pick {len(prompts)}",
                "virality_score": 90 + len(prompts),
                "spans": [{"start_segment_id": seam_ids[0], "end_segment_id": seam_ids[-1]}],
            })
        if len(prompts) == 2:
            clips.append({
                "title": "Partial seam pick",
                "virality_score": 80,
                "spans": [{"start_segment_id": seam_ids[1], "end_segment_id": seam_ids[1]}],
            })
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": json.dumps({"clips": clips})}]}}],
        })

    adapter = LiveCuratorAdapter(
        settings_provider=lambda: Settings(
            _env_file=None, gemini_api_key="gem_key", curator_max_prompt_chars=2000,
        ),
        http_client_factory=_make_client_factory(handler),
    )
    plan = adapter.curate_transcript(transcript, min_clip_sec=10, max_clip_sec=30, max_clips=3)
    assert len(prompts) >= 3
    assert all(f"=== PRIMARY CHUNK {index}/{len(prompts)} ===" in prompt
               for index, prompt in enumerate(prompts, start=1))
    assert all(len(prompt) <= 2000 for prompt in prompts)
    assert len(plan.clips) == 1
    assert plan.clips[0].title == "Seam pick 2"
    assert plan.clips[0].segment_ids == seam_ids
    assert plan.clips[0].end - plan.clips[0].start == 11


@pytest.mark.parametrize(
    ("rows", "pick", "expected", "max_clip_sec"),
    [
        # Extend by two segments to a complete Indonesian/English sentence.
        ([(0, 10, "Ini works karena"), (10.1, 12, "the model needs"),
          (12.2, 16, "lebih banyak context!”")], (0, 0), (0, 2), 20),
        # The next segment ends at a natural pause or a speaker turn.
        ([(0, 10, "This works karena"), (10.1, 14, "kita test dulu"),
          (14.45, 18, "The unrelated topic")], (0, 0), (0, 1), 20),
        ([(0, 10, "This works karena"), (10.1, 14, "kita test dulu"),
          (14.1, 18, "Other speaker", "speaker_1")], (0, 0), (0, 1), 20),
        # A dangling ender can bridge uncertain speaker labels.
        ([(0, 10, "We looked for"), (10.1, 15, "jawaban baru.", None)], (0, 0), (0, 1), 20),
        # Do not take an extension beyond the ceiling or one that fails to close a clause.
        ([(0, 10, "Ini works karena"), (10.1, 12.1, "kita test dulu.")], (0, 0), (0, 0), 10),
        ([(0, 10, "Ini works karena"), (10.1, 12, "the first step"),
          (12.1, 14, "dan then we"), (14.1, 16, "finally finish.")], (0, 0), (0, 0), 20),
        # Prefer a forward step if the rest of the clip meets its floor.
        ([(0, 4, "We picked that"), (4.4, 8, "karena it works."),
          (8.1, 20, "Here is the demo.")], (1, 2), (2, 2), 20),
        # Back up when stepping forward would leave less than eight seconds.
        ([(0, 4, "Ini jalan"), (4.4, 8, "but the rollout took time."),
          (8.1, 15, "Here's why.")], (1, 2), (0, 2), 20),
        # If both directions break duration guardrails, retain the original pick.
        ([(0, 4, "Ini jalan"), (4.4, 8, "so it took time."),
          (8.1, 15, "Here's why.")], (1, 2), (1, 2), 12),
        # Terminal punctuation, a pause, and a speaker turn override connectors.
        ([(0, 4, "Ini jalan."), (4.1, 15, "Tapi the result was unexpected.")],
         (1, 1), (1, 1), 20),
        ([(0, 4, "Ini jalan"), (4.45, 15, "But the result was unexpected and"),
          (15.45, 20, "Another topic")], (1, 1), (1, 1), 20),
        ([(0, 4, "Ini jalan"), (4.1, 15, "But the result matters and", "speaker_1"),
          (15.1, 20, "Another topic")], (1, 1), (1, 1), 20),
        # An unfinished prior segment is enough to indicate a tight mid-clause start.
        ([(0, 4, "I found"), (4.34, 9, "the answer here."), (9.1, 20, "Ini hasilnya.")],
         (1, 2), (2, 2), 20),
        # Trim to the latest clean boundary if the floor permits it.
        ([(0, 8, "Here is the setup."), (8.1, 11, "Ini lanjut karena"),
          (11.1, 16, "we need more context.")], (0, 2), (0, 0), 10),
        ([(0, 7, "Here is the setup."), (7.1, 11, "Ini lanjut karena"),
          (11.1, 16, "we need more context.")], (0, 2), (0, 1), 10),
    ],
)
def test_resolve_mixed_language_boundaries(rows, pick, expected, max_clip_sec) -> None:
    segments = [
        TranscriptSegment(
            id=f"S{idx:03}", start=start, end=end, text=text,
            speaker=speaker[0] if speaker else "speaker_0",
        )
        for idx, (start, end, text, *speaker) in enumerate(rows)
    ]
    transcript = TranscriptArtifact(
        provider="deepgram", language="id", stage="word_precise", segments=segments,
    )
    plan = resolve_clips_from_llm_json(
        {"clips": [{"start_segment_id": segments[pick[0]].id, "end_segment_id": segments[pick[1]].id}]},
        transcript, provider="gemini", model="gemini-test", min_clip_sec=10, max_clip_sec=max_clip_sec,
    )
    clip = plan.clips[0]
    assert clip.segment_ids == [seg.id for seg in segments[expected[0]:expected[1] + 1]]
    assert clip.start == segments[expected[0]].start
    assert clip.end == segments[expected[1]].end


def test_boundary_extension_respects_total_duration_of_jump_cut_clip() -> None:
    segments = [
        TranscriptSegment(id="S001", start=0, end=12, text="This works selama"),
        TranscriptSegment(id="S002", start=12.1, end=18, text="kita test dulu."),
        TranscriptSegment(id="S003", start=40, end=50, text="Here's the payoff."),
    ]
    transcript = TranscriptArtifact(
        provider="deepgram", language="id", stage="word_precise", segments=segments,
    )
    plan = resolve_clips_from_llm_json(
        {"clips": [{"spans": [
            {"start_segment_id": "S001", "end_segment_id": "S001"},
            {"start_segment_id": "S003", "end_segment_id": "S003"},
        ]}]},
        transcript, provider="gemini", model="gemini-test", min_clip_sec=20, max_clip_sec=20,
    )
    assert [span.segment_ids for span in plan.clips[0].spans] == [["S001"], ["S003"]]
    assert sum(span.end - span.start for span in plan.clips[0].spans) == 22


def test_system_prompt_guides_mixed_indonesian_and_english_edits() -> None:
    prompt = build_system_prompt(transcript_language="id")
    assert "mixed Indonesian and English speech" in prompt
    assert "clean hook at a sentence boundary, speech pause, or speaker turn" in prompt
    assert "Close complete clauses even when STT punctuation is sparse" in prompt
    assert "Preserve natural mixed-language phrasing in `title` and `hook` without forcing translation" in prompt
    assert "within the requested output language" in build_system_prompt(output_language="English")
