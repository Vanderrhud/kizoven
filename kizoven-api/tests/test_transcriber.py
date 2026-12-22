"""Unit tests for Live Block 2 (`transcriber`): Audio-Always Deepgram `nova-3` Cloud-to-Cloud & Sentence Segmenter."""

import json
from pathlib import Path

import httpx
import pytest

from app.tools.clipper.blocks.base import BlockContext
from app.tools.clipper.blocks.transcriber import (
    LiveTranscriberAdapter,
    build_deepgram_listen_url,
    parse_deepgram_response,
    sanitize_keyterms,
    validate_nova3_language_hint,
)
from app.platform.config import Settings
from app.tools.clipper.contracts.schemas import MetaArtifact
from app.platform.storage.workspace import JobWorkspace
from app.platform.storage.adapter import R2StorageAdapter
from tests.test_storage_adapter import FakeS3Client


def _make_client_factory(handler):
    transport = httpx.MockTransport(handler)
    return lambda timeout: httpx.Client(transport=transport, timeout=timeout)


def _setup_audio_job(
    tmp_path: Path, job_id: str, detected_language: str | None = None
) -> tuple[JobWorkspace, BlockContext]:
    ws = JobWorkspace(tmp_path, job_id)
    ws.ensure_dirs()
    audio_file = ws.resolve_artifact_path("01_audio.mp3")
    audio_file.write_bytes(b"FAKE_MP3_BYTES")
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id=job_id,
            source_type="uploaded_media",
            source_uri=f"temp/jobs/{job_id}/input.mp4",
            title="Audio Job",
            duration_sec=30.0,
            ingest_mode="audio_first",
            caption_path=None,
            audio_path="01_audio.mp3",
            detected_language=detected_language,
        ),
    )
    ctx = BlockContext(
        job_id=job_id,
        source_type="uploaded_media",
        source_uri=f"temp/jobs/{job_id}/input.mp4",
        title="Audio Job",
        workspace=ws,
    )
    return ws, ctx


def test_nova3_url_parameters_language_whitelist_and_keyterm_hygiene() -> None:
    # Default: detect_language=true, diarize_model=latest, NEVER diarize=true
    u_default = build_deepgram_listen_url()
    assert "model=nova-3" in u_default
    assert "smart_format=true" in u_default
    assert "diarize_model=latest" in u_default
    assert "diarize=true" not in u_default
    assert "detect_language=true" in u_default

    # Dirty platform tag rejected -> falls back to detect_language=true
    assert validate_nova3_language_hint("en-np7-2puul7o") is None
    u_dirty = build_deepgram_listen_url(language_hint="en-np7-2puul7o")
    assert "detect_language=true" in u_dirty
    assert "language_hint=" not in u_dirty

    # Valid ISO-639-1 tag uses language=multi&language_hint=ja
    assert validate_nova3_language_hint("ja-JP") == "ja"
    u_ja = build_deepgram_listen_url(language_hint="ja-JP")
    assert "language=multi&language_hint=ja" in u_ja

    # Strict keyterm hygiene rejects commas, `:weight`, and long titles
    terms = sanitize_keyterms(
        ["Deepgram", "a,b", "boost:0.5", "Very Long Raw Video Title With Too Many Words", "Nova 3"]
    )
    assert terms == ["Deepgram", "Nova 3"]
    u_kt = build_deepgram_listen_url(keyterms=terms)
    assert "keyterm=Deepgram&keyterm=Nova+3" in u_kt


def test_sentence_boundary_segmenter_splits_long_utterance_and_filters_noise() -> None:
    # 28-second single utterance containing 3 sentences separated by '.', '?', '!'
    payload = {
        "results": {
            "channels": [{"alternatives": [{"languages": ["en"]}]}],
            "utterances": [
                {
                    "start": 0.0,
                    "end": 0.4,
                    "confidence": 0.12,
                    "transcript": "uh",
                    "words": [{"word": "uh", "start": 0.0, "end": 0.4, "confidence": 0.12}],
                },
                {
                    "start": 1.0,
                    "end": 29.0,
                    "speaker": 0,
                    "confidence": 0.96,
                    "transcript": "First sentence takes nine seconds. Second sentence asks a question? Third sentence ends strong!",
                    "words": [
                        {"punctuated_word": "First", "start": 1.0, "end": 3.0, "speaker": 0},
                        {"punctuated_word": "sentence", "start": 3.1, "end": 6.0, "speaker": 0},
                        {"punctuated_word": "takes", "start": 6.1, "end": 8.0, "speaker": 0},
                        {"punctuated_word": "seconds.", "start": 8.1, "end": 10.0, "speaker": 0},
                        {"punctuated_word": "Second", "start": 10.5, "end": 13.0, "speaker": 0},
                        {"punctuated_word": "sentence", "start": 13.1, "end": 16.0, "speaker": 0},
                        {"punctuated_word": "question?", "start": 16.1, "end": 19.5, "speaker": 0},
                        {"punctuated_word": "Third", "start": 20.0, "end": 23.0, "speaker": 0},
                        {"punctuated_word": "sentence", "start": 23.1, "end": 26.0, "speaker": 0},
                        {"punctuated_word": "strong!", "start": 26.1, "end": 29.0, "speaker": 0},
                    ],
                },
            ],
        }
    }
    tx = parse_deepgram_response(payload)
    assert tx.language == "en"  # read from alternatives[0].languages[0]
    assert tx.provider == "deepgram"
    assert tx.stage == "word_precise"
    assert [s.id for s in tx.segments] == ["S001", "S002", "S003"]
    assert tx.segments[0].start == 1.0 and tx.segments[0].end == 10.0
    assert tx.segments[1].start == 10.5 and tx.segments[1].end == 19.5
    assert tx.segments[2].start == 20.0 and tx.segments[2].end == 29.0


def test_deepgram_r2_cloud_to_cloud_presigned_url_passing(tmp_path: Path) -> None:
    ws, ctx = _setup_audio_job(tmp_path, "job_dg_r2", detected_language="id")
    fake_s3 = FakeS3Client()
    r2 = R2StorageAdapter(
        account_id="acc",
        access_key_id="key",
        secret_access_key="sec",
        bucket_name="autoclipper",
        s3_client=fake_s3,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.deepgram.com"
        assert request.headers["authorization"] == "Token dg_r2_key"
        assert request.headers["content-type"] == "application/json"
        assert "diarize_model=latest" in str(request.url)
        assert "diarize=true" not in str(request.url)
        body = json.loads(request.content)
        assert "url" in body
        assert "temp/jobs/job_dg_r2/01_audio.mp3" in body["url"]
        return httpx.Response(
            200,
            json={
                "results": {
                    "channels": [{"detected_language": "id"}],
                    "utterances": [
                        {
                            "start": 0.5,
                            "end": 3.0,
                            "speaker": 0,
                            "transcript": "Halo semuanya.",
                            "words": [
                                {"punctuated_word": "Halo", "start": 0.5, "end": 1.2, "speaker": 0},
                                {"punctuated_word": "semuanya.", "start": 1.3, "end": 3.0, "speaker": 0},
                            ],
                        }
                    ],
                }
            },
        )

    adapter = LiveTranscriberAdapter(
        settings_provider=lambda: Settings(
            storage_backend="r2",
            deepgram_api_key="dg_r2_key",
            r2_account_id="acc",
            r2_access_key_id="key",
            r2_secret_access_key="sec",
            r2_bucket_name="autoclipper",
        ),
        storage_provider=lambda _cfg: r2,
        http_client_factory=_make_client_factory(handler),
    )
    out = adapter.run(ctx)
    assert out.provider == "deepgram"
    assert out.stage == "word_precise"
    assert out.segments[0].speaker == "speaker_0"


def test_missing_deepgram_api_key_raises_actionable_error(tmp_path: Path) -> None:
    ws, ctx = _setup_audio_job(tmp_path, "job_dg_nokey")
    adapter = LiveTranscriberAdapter(
        settings_provider=lambda: Settings(deepgram_api_key="")
    )
    with pytest.raises(RuntimeError) as exc_info:
        adapter.run(ctx)
    assert "DEEPGRAM_API_KEY" in str(exc_info.value)


def test_music_video_empty_deepgram_retries_multi_then_rescues_from_captions(
    tmp_path: Path,
) -> None:
    from app.tools.clipper.contracts.schemas import CaptionCue, CoarseCaptionArtifact

    ws, ctx = _setup_audio_job(tmp_path, "job_dg_music", detected_language="en-np7-2puul7o")
    ws.write_json_artifact(
        "01_captions.json",
        CoarseCaptionArtifact(
            source="youtube_caption",
            language="en-np7-2puul7o",
            is_auto_generated=False,
            segments=[
                CaptionCue(id="S001", start=30.0, end=34.0, text="IF I WAS TO TALK ABOUT THE WORDS"),
                CaptionCue(id="S002", start=34.5, end=39.0, text="THEY WOULD HURT"),
            ],
        ),
    )

    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(
            200,
            json={"results": {"channels": [{"alternatives": [{"transcript": "", "words": []}]}], "utterances": []}},
        )

    adapter = LiveTranscriberAdapter(
        settings_provider=lambda: Settings(storage_backend="local", deepgram_api_key="dg_key"),
        http_client_factory=_make_client_factory(handler),
    )
    tx = adapter.run(ctx)
    # 1st: nova-3 detect_language=true; 2nd: nova-3 language=multi; 3rd: whisper-large vocal rescue -> then captions
    assert len(seen_urls) == 3
    assert "detect_language=true" in seen_urls[0]
    assert "language=multi" in seen_urls[1]
    assert "model=whisper-large" in seen_urls[2]
    assert tx.provider == "caption_fallback"
    assert tx.language == "en"
    assert tx.stage == "word_precise"
    assert len(tx.segments) == 2
    assert len(tx.segments[0].words) == 8


def test_music_video_rescues_sung_lyrics_via_deepgram_whisper_large(tmp_path: Path) -> None:
    ws, ctx = _setup_audio_job(tmp_path, "job_dg_whisper_concert")
    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "model=whisper-large" in url:
            seen_models.append("whisper-large")
            return httpx.Response(
                200,
                json={
                    "results": {
                        "channels": [{"detected_language": "en"}],
                        "utterances": [
                            {
                                "start": 30.84,
                                "end": 34.4,
                                "speaker": 0,
                                "transcript": "If I was to talk about the words.",
                                "words": [
                                    {"punctuated_word": "If", "start": 30.84, "end": 31.08, "speaker": 0},
                                    {"punctuated_word": "I", "start": 31.08, "end": 31.5, "speaker": 0},
                                    {"punctuated_word": "was", "start": 31.5, "end": 31.78, "speaker": 0},
                                    {"punctuated_word": "to", "start": 31.8, "end": 32.1, "speaker": 0},
                                    {"punctuated_word": "talk", "start": 32.1, "end": 32.8, "speaker": 0},
                                    {"punctuated_word": "about", "start": 32.9, "end": 33.4, "speaker": 0},
                                    {"punctuated_word": "the", "start": 33.4, "end": 33.7, "speaker": 0},
                                    {"punctuated_word": "words.", "start": 33.7, "end": 34.4, "speaker": 0},
                                ],
                            }
                        ],
                    }
                },
            )
        seen_models.append("nova-3")
        return httpx.Response(
            200,
            json={"results": {"channels": [{"alternatives": [{"transcript": "", "words": []}]}], "utterances": []}},
        )

    adapter = LiveTranscriberAdapter(
        settings_provider=lambda: Settings(storage_backend="local", deepgram_api_key="dg_key"),
        http_client_factory=_make_client_factory(handler),
    )
    tx = adapter.run(ctx)
    assert seen_models == ["nova-3", "nova-3", "whisper-large"]
    assert tx.provider == "deepgram_whisper"
    assert tx.language == "en"
    assert tx.stage == "word_precise"
    assert len(tx.segments) == 1
    assert tx.segments[0].start == 30.84
    assert len(tx.segments[0].words) == 8


def test_sparse_nova3_on_heavy_bgm_triggers_whisper_large_upgrade(tmp_path: Path) -> None:
    ws = JobWorkspace(tmp_path, "job_dg_sparse_bgm")
    ws.ensure_dirs()
    ws.resolve_artifact_path("01_audio.mp3").write_bytes(b"FAKE_MP3")
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_dg_sparse_bgm",
            source_type="external_url",
            source_uri="https://example.com/music_vlog",
            title="Heavy BGM Vlog",
            duration_sec=180.0,
            ingest_mode="audio_first",
            audio_path="01_audio.mp3",
            detected_language="en",
        ),
    )
    ctx = BlockContext(
        job_id="job_dg_sparse_bgm",
        source_type="external_url",
        source_uri="https://example.com/music_vlog",
        title="Heavy BGM Vlog",
        workspace=ws,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if "model=whisper-large" in str(request.url):
            words = [
                {"punctuated_word": f"word{i}", "start": float(i), "end": float(i) + 0.5, "speaker": 0}
                for i in range(1, 25)
            ]
            return httpx.Response(
                200,
                json={
                    "results": {
                        "channels": [{"detected_language": "en"}],
                        "utterances": [
                            {
                                "start": 1.0,
                                "end": 25.0,
                                "speaker": 0,
                                "transcript": " ".join(w["punctuated_word"] for w in words),
                                "words": words,
                            }
                        ],
                    }
                },
            )
        # nova-3 only caught 2 intro words out of a 180s video
        return httpx.Response(
            200,
            json={
                "results": {
                    "channels": [{"detected_language": "en"}],
                    "utterances": [
                        {
                            "start": 0.5,
                            "end": 1.5,
                            "speaker": 0,
                            "transcript": "Hey guys.",
                            "words": [
                                {"punctuated_word": "Hey", "start": 0.5, "end": 0.9, "speaker": 0},
                                {"punctuated_word": "guys.", "start": 1.0, "end": 1.5, "speaker": 0},
                            ],
                        }
                    ],
                }
            },
        )

    adapter = LiveTranscriberAdapter(
        settings_provider=lambda: Settings(storage_backend="local", deepgram_api_key="dg_key"),
        http_client_factory=_make_client_factory(handler),
    )
    tx = adapter.run(ctx)
    assert tx.provider == "deepgram_whisper"
    assert sum(len(s.words) for s in tx.segments) == 24


def test_silent_and_mute_video_builds_visual_timeline_with_zero_burned_subtitles(
    tmp_path: Path,
) -> None:
    from app.tools.clipper.blocks.renderer import generate_ass_subtitles, has_ass_dialogue_events
    from app.tools.clipper.contracts.schemas import HeatmapPeak, VideoChapter

    ws = JobWorkspace(tmp_path, "job_mute_20s")
    ws.ensure_dirs()
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_mute_20s",
            source_type="uploaded_media",
            source_uri="temp/jobs/job_mute_20s/input.mp4",
            title="Silent 20s Demo",
            duration_sec=20.0,
            ingest_mode="audio_first",
            caption_path=None,
            audio_path=None,
            chapters=[VideoChapter(start_time=0.0, end_time=10.0, title="Product Reveal")],
            heatmap_peaks=[HeatmapPeak(start_time=12.0, end_time=18.0, value=0.92)],
        ),
    )
    ctx = BlockContext(
        job_id="job_mute_20s",
        source_type="uploaded_media",
        source_uri="temp/jobs/job_mute_20s/input.mp4",
        title="Silent 20s Demo",
        workspace=ws,
    )
    # Mute video (audio_path=None) skips STT cleanly without error
    adapter = LiveTranscriberAdapter(
        settings_provider=lambda: Settings(storage_backend="local", deepgram_api_key="dg_key"),
    )
    tx = adapter.run(ctx)
    assert tx.provider == "visual_timeline"
    assert tx.segments[0].start == 0.0
    assert tx.segments[-1].end == 20.0
    assert all(seg.words == [] for seg in tx.segments)

    # Renderer strips [...] markers -> zero Dialogue lines -> zero fake subtitles burned in!
    ass_text = generate_ass_subtitles(tx, trim_start_sec=0.0, trim_end_sec=20.0)
    assert has_ass_dialogue_events(ass_text) is False


def test_whisper_confidence_guard_filters_hallucinations_and_respects_official_manual_captions(
    tmp_path: Path,
) -> None:
    from app.tools.clipper.contracts.schemas import CaptionCue, CoarseCaptionArtifact

    # Case 1: Whisper returns hallucination + low-confidence gibberish (<0.55) -> dropped cleanly, falls back to visual_timeline
    ws1, ctx1 = _setup_audio_job(tmp_path, "job_dg_halluc")

    def handler_halluc(request: httpx.Request) -> httpx.Response:
        if "model=whisper-large" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "results": {
                        "channels": [{"detected_language": "en"}],
                        "utterances": [
                            {"start": 1.0, "end": 3.0, "confidence": 0.92, "transcript": "Thank you for watching."},
                            {"start": 5.0, "end": 8.0, "confidence": 0.41, "transcript": "mumbled distorted noise"},
                        ],
                    }
                },
            )
        return httpx.Response(200, json={"results": {"channels": [], "utterances": []}})

    adapter1 = LiveTranscriberAdapter(
        settings_provider=lambda: Settings(storage_backend="local", deepgram_api_key="dg_key"),
        http_client_factory=_make_client_factory(handler_halluc),
    )
    tx1 = adapter1.run(ctx1)
    assert tx1.provider == "visual_timeline"

    # Case 2: Whisper passes (>=0.55) but avg confidence < 0.72 AND official manual captions exist -> prefer manual captions
    ws2, ctx2 = _setup_audio_job(tmp_path, "job_dg_manual_cap")
    ws2.write_json_artifact(
        "01_captions.json",
        CoarseCaptionArtifact(
            source="youtube_caption",
            language="en",
            is_auto_generated=False,
            segments=[
                CaptionCue(id="S001", start=1.0, end=5.0, text="Official accurate lyrics line"),
            ],
        ),
    )

    def handler_low_conf(request: httpx.Request) -> httpx.Response:
        if "model=whisper-large" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "results": {
                        "channels": [{"detected_language": "en"}],
                        "utterances": [
                            {
                                "start": 1.0,
                                "end": 5.0,
                                "confidence": 0.63,
                                "transcript": "Official misheard lyric line",
                                "words": [
                                    {"punctuated_word": "Official", "start": 1.0, "end": 2.0, "confidence": 0.65},
                                    {"punctuated_word": "misheard", "start": 2.1, "end": 3.2, "confidence": 0.61},
                                    {"punctuated_word": "lyric", "start": 3.3, "end": 4.2, "confidence": 0.62},
                                    {"punctuated_word": "line", "start": 4.3, "end": 5.0, "confidence": 0.64},
                                ],
                            }
                        ],
                    }
                },
            )
        return httpx.Response(200, json={"results": {"channels": [], "utterances": []}})

    adapter2 = LiveTranscriberAdapter(
        settings_provider=lambda: Settings(storage_backend="local", deepgram_api_key="dg_key"),
        http_client_factory=_make_client_factory(handler_low_conf),
    )
    tx2 = adapter2.run(ctx2)
    assert tx2.provider == "caption_fallback"
    assert tx2.segments[0].text == "Official accurate lyrics line"


def test_visual_timeline_ffmpeg_audio_energy_detects_quiet_and_peak_segments(
    tmp_path: Path,
) -> None:
    import subprocess
    from app.tools.clipper.blocks.renderer import generate_ass_subtitles, has_ass_dialogue_events
    from app.tools.clipper.blocks.transcriber import build_visual_timeline_transcript

    # Generate 24s MP3: 0..12s silence, 12..18s soft hum (-24dB), 18..24s loud climax (-2dB)
    audio_mp3 = tmp_path / "dynamic_24s.mp3"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=12",
            "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=16000:duration=6,volume=0.06",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=6,volume=0.8",
            "-filter_complex", "[0:a][1:a][2:a]concat=n=3:v=0:a=1[aout]",
            "-map", "[aout]",
            "-c:a", "libmp3lame", "-b:a", "32k",
            str(audio_mp3),
        ],
        check=True,
        capture_output=True,
    )
    meta = MetaArtifact(
        job_id="job_energy_24s",
        source_type="uploaded_media",
        source_uri="dynamic_24s.mp4",
        title="Action Clip With Silent Intro",
        duration_sec=24.0,
        ingest_mode="audio_first",
        audio_path="01_audio.mp3",
    )
    tx = build_visual_timeline_transcript(meta, audio_path=audio_mp3)
    assert tx.provider == "visual_timeline"
    assert len(tx.segments) == 4
    # First 12s (S001, S002) should be flagged [visual quiet]; final 6s (S004) should be [visual audio_peak ...]
    assert tx.segments[0].text == "[visual quiet]"
    assert tx.segments[1].text == "[visual quiet]"
    assert tx.segments[3].text.startswith("[visual audio_peak")
    # Still produces zero burned subtitles!
    ass_text = generate_ass_subtitles(tx, trim_start_sec=0.0, trim_end_sec=24.0)
    assert has_ass_dialogue_events(ass_text) is False


def test_transcriber_forwards_sanitized_job_config_keyterms(tmp_path: Path) -> None:
    ws = JobWorkspace(tmp_path, "job_dg_keyterms")
    ws.ensure_dirs()
    ws.resolve_artifact_path("01_audio.mp3").write_bytes(b"FAKE_MP3")
    ws.write_json_artifact(
        "01_meta.json",
        MetaArtifact(
            job_id="job_dg_keyterms",
            source_type="uploaded_media",
            source_uri="input.mp4",
            title="Keyterm Talk",
            duration_sec=20.0,
            ingest_mode="audio_first",
            audio_path="01_audio.mp3",
        ),
    )
    from app.tools.clipper.contracts.schemas import JobConfig

    ctx = BlockContext(
        job_id="job_dg_keyterms",
        source_type="uploaded_media",
        source_uri="input.mp4",
        title="Keyterm Talk",
        workspace=ws,
        job_config=JobConfig(keyterms=["Antigravity", "bad,term:2", "Klipers"]),
    )
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "results": {
                    "channels": [{"detected_language": "id"}],
                    "utterances": [
                        {
                            "start": 0.5,
                            "end": 3.0,
                            "speaker": 0,
                            "transcript": "Halo Klipers dan Antigravity.",
                            "words": [
                                {"punctuated_word": "Halo", "start": 0.5, "end": 1.0, "speaker": 0},
                                {"punctuated_word": "Klipers", "start": 1.0, "end": 1.8, "speaker": 0},
                                {"punctuated_word": "dan", "start": 1.8, "end": 2.1, "speaker": 0},
                                {"punctuated_word": "Antigravity.", "start": 2.1, "end": 3.0, "speaker": 0},
                            ],
                        }
                    ],
                }
            },
        )

    adapter = LiveTranscriberAdapter(
        settings_provider=lambda: Settings(storage_backend="local", deepgram_api_key="dg_key"),
        http_client_factory=_make_client_factory(handler),
    )
    tx = adapter.run(ctx)
    assert len(seen_urls) == 1
    assert "keyterm=Antigravity" in seen_urls[0]
    assert "keyterm=Klipers" in seen_urls[0]
    assert "bad" not in seen_urls[0]
    assert tx.language == "id"


def test_untimed_channel_alternatives_are_rejected_and_timed_alternatives_preserved() -> None:
    # 1. Transcript with empty words list must NOT be compressed into 0..0.1s
    payload_no_words = {
        "results": {
            "channels": [
                {
                    "detected_language": "en",
                    "alternatives": [
                        {"transcript": "Untimed whole text without word timestamps.", "confidence": 0.9, "words": []}
                    ],
                }
            ],
            "utterances": [],
        }
    }
    with pytest.raises(RuntimeError, match="empty transcript"):
        parse_deepgram_response(payload_no_words)

    # 2. Words missing start/end or containing null/zero-duration timestamps must be rejected
    for bad_words in (
        [{"word": "hello"}, {"word": "world"}],
        [{"word": "hello", "start": None, "end": 1.0}, {"word": "world", "start": 1.0, "end": None}],
        [{"word": "hello", "start": 0.0, "end": 0.0}, {"word": "world", "start": 0.0, "end": 0.0}],
    ):
        payload_bad_words = {
            "results": {
                "channels": [
                    {
                        "detected_language": "en",
                        "alternatives": [
                            {"transcript": "hello world", "confidence": 0.9, "words": bad_words}
                        ],
                    }
                ],
                "utterances": [],
            }
        }
        with pytest.raises(RuntimeError, match="empty transcript"):
            parse_deepgram_response(payload_bad_words)

    # 3. Properly timed channel alternative (when utterances is empty) still parses normally
    payload_timed = {
        "results": {
            "channels": [
                {
                    "detected_language": "en",
                    "alternatives": [
                        {
                            "transcript": "Timed fallback sentence.",
                            "confidence": 0.92,
                            "words": [
                                {"punctuated_word": "Timed", "start": 2.0, "end": 2.5},
                                {"punctuated_word": "fallback", "start": 2.5, "end": 3.1},
                                {"punctuated_word": "sentence.", "start": 3.1, "end": 4.0},
                            ],
                        }
                    ],
                }
            ],
            "utterances": [],
        }
    }
    tx = parse_deepgram_response(payload_timed)
    assert len(tx.segments) == 1
    assert tx.segments[0].start == 2.0
    assert tx.segments[0].end == 4.0


def test_untimed_channel_alternative_triggers_fallback_in_live_adapter(tmp_path: Path) -> None:
    ws, ctx = _setup_audio_job(tmp_path, "job_dg_untimed_alt")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": {
                    "channels": [
                        {
                            "detected_language": "en",
                            "alternatives": [
                                {
                                    "transcript": "Untimed phantom line.",
                                    "confidence": 0.85,
                                    "words": [],
                                }
                            ],
                        }
                    ],
                    "utterances": [],
                }
            },
        )

    adapter = LiveTranscriberAdapter(
        settings_provider=lambda: Settings(storage_backend="local", deepgram_api_key="dg_key"),
        http_client_factory=_make_client_factory(handler),
    )
    tx = adapter.run(ctx)
    assert tx.provider == "visual_timeline"
