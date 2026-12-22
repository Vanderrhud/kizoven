"""Live Block 2 (`transcriber`) adapter: Audio-Always Deepgram `nova-3` (Cloud-to-Cloud R2 URL) & Sentence-Boundary Segmenter."""

from __future__ import annotations

import array
import math
import re
import subprocess
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote_plus

import httpx

from app.tools.clipper.blocks.base import BlockAdapter, BlockContext
from app.platform.config import Settings, get_settings
from app.tools.clipper.contracts.schemas import (
    CoarseCaptionArtifact,
    MetaArtifact,
    TranscriptArtifact,
    TranscriptSegment,
    WordTimestamp,
)
from app.platform.storage.adapter import StorageAdapter, create_storage_adapter

# Official Deepgram Nova-3 multilingual ISO-639-1 base language allowlist
NOVA3_MULTILINGUAL_LANGS: frozenset[str] = frozenset(
    {
        "ar", "be", "bg", "bn", "bs", "ca", "cs", "da", "de", "el",
        "en", "es", "et", "fa", "fi", "fr", "he", "hi", "hr", "hu",
        "id", "it", "ja", "kn", "ko", "lt", "lv", "mk", "mr", "ms",
        "nl", "no", "pl", "pt", "ro", "ru", "sk", "sl", "sr", "sv",
        "ta", "te", "th", "tl", "tr", "uk", "ur", "vi", "zh",
    }
)
_CLEAN_ISO_HINT_RE = re.compile(r"^[a-z]{2}(?:-[a-zA-Z]{2})?$")
_NOISE_ONLY_RE = re.compile(r"^(?:\[[^\]]+\]|\([^)]+\)|[.,!?\s♪♫♬]+)$")
_WHISPER_HALLUCINATION_RE = re.compile(
    r"^(?:thank(?:s|\s+you)\s+(?:so\s+much\s+)?for\s+watching|"
    r"(?:please\s+)?subscribe(?:\s+to\s+(?:my|the|our)\s+channel)?|"
    r"mbc\s+news|subtitles?\s+by\b.*|captioning\s+by\b.*|"
    r"transcribed\s+by\b.*|amara\.org)[.!\s]*$",
    re.IGNORECASE,
)
_SENTENCE_END_CHARS = (".", "?", "!")
WHISPER_MIN_SEG_CONFIDENCE = 0.55
WHISPER_PREFER_MANUAL_CAPTION_CONFIDENCE = 0.72


def validate_nova3_language_hint(raw_hint: str | None) -> str | None:
    """Strictly validate an ISO-639-1 language hint against the Nova-3 allowlist.

    Rejects malformed platform strings (e.g. `en-np7-2puul7o`) so HTTP 400 errors
    from invalid `language_hint` values never occur.
    """
    cleaned = str(raw_hint or "").strip()
    if not cleaned or cleaned.lower() in ("und", "auto", "none", "multi"):
        return None
    if not _CLEAN_ISO_HINT_RE.match(cleaned):
        return None
    base = cleaned.split("-")[0].lower()
    return base if base in NOVA3_MULTILINGUAL_LANGS else None


def sanitize_keyterms(keyterms: list[str] | None, *, max_terms: int = 50) -> list[str]:
    """Enforce strict Deepgram `nova-3` keyterm hygiene (no commas, semicolons, or `:weight`)."""
    if not keyterms:
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in keyterms:
        term = str(raw or "").strip()
        if not term:
            continue
        if "," in term or ";" in term or "\n" in term or ":" in term:
            continue
        if len(term.split()) > 4:
            continue
        low = term.lower()
        if low in seen:
            continue
        seen.add(low)
        cleaned.append(term)
        if len(cleaned) >= max_terms:
            break
    return cleaned


def build_deepgram_listen_url(
    *,
    language_hint: str | None = None,
    keyterms: list[str] | None = None,
    force_multi: bool = False,
) -> str:
    """Build official Deepgram `/v1/listen` URL for `nova-3` (`diarize_model=latest`, never `diarize=true`)."""
    params = [
        "model=nova-3",
        "smart_format=true",
        "diarize_model=latest",
        "utterances=true",
    ]
    valid_hint = validate_nova3_language_hint(language_hint)
    if valid_hint:
        params.append("language=multi")
        params.append(f"language_hint={valid_hint}")
    elif force_multi:
        params.append("language=multi")
    else:
        params.append("detect_language=true")

    for term in sanitize_keyterms(keyterms):
        params.append(f"keyterm={quote_plus(term)}")

    return "https://api.deepgram.com/v1/listen?" + "&".join(params)


def build_deepgram_whisper_url() -> str:
    """Build Deepgram `/v1/listen` URL for hosted `whisper-large` (singing/music/heavy-BGM rescue)."""
    return (
        "https://api.deepgram.com/v1/listen?"
        "model=whisper-large&smart_format=true&diarize_model=latest&utterances=true&detect_language=true"
    )


def _count_transcript_words(tx: TranscriptArtifact | None) -> int:
    if tx is None:
        return 0
    return sum(
        len(seg.words) if seg.words else len((seg.text or "").split())
        for seg in tx.segments
    )


def _is_suspiciously_sparse(tx: TranscriptArtifact | None, duration_sec: float) -> bool:
    """Return True when `nova-3` returned 0 words or implausibly sparse speech on longer audio (heavy BGM/vocals)."""
    if tx is None:
        return True
    if duration_sec < 45.0:
        return False
    min_expected_words = max(12, int(duration_sec * 0.08))
    return _count_transcript_words(tx) < min_expected_words


def interpolate_words(
    text: str, start: float, end: float, speaker: str | None = None
) -> list[WordTimestamp]:
    """Distribute `[start, end]` proportionally across whitespace-split words."""
    tokens = [tok for tok in text.split() if tok]
    if not tokens:
        return []
    duration = max(0.05, end - start)
    weights = [max(1, len(tok)) for tok in tokens]
    total_weight = float(sum(weights))

    words: list[WordTimestamp] = []
    cursor = start
    for idx, (tok, w) in enumerate(zip(tokens, weights)):
        if idx == len(tokens) - 1:
            word_end = max(cursor, end)
        else:
            word_end = round(cursor + duration * (w / total_weight), 3)
            word_end = max(cursor, min(end, word_end))
        words.append(
            WordTimestamp(
                word=tok,
                start=round(cursor, 3),
                end=round(word_end, 3),
                speaker=speaker,
            )
        )
        cursor = word_end
    return words


def segment_utterance_by_sentences(
    *,
    words: list[WordTimestamp],
    text: str,
    speaker: str | None,
    start: float,
    end: float,
    min_seg_sec: float = 0.8,
    max_seg_sec: float = 10.0,
) -> list[TranscriptSegment]:
    """Split a long utterance at sentence boundaries (`.`, `?`, `!`) or speaker changes into ~2-10s segments."""
    if not words:
        clean = text.strip()
        if not clean:
            return []
        return [
            TranscriptSegment(
                id="S000",
                start=round(start, 3),
                end=round(max(start + 0.05, end), 3),
                text=clean,
                speaker=speaker,
                words=interpolate_words(clean, start, end, speaker=speaker),
            )
        ]

    chunks: list[list[WordTimestamp]] = []
    cur: list[WordTimestamp] = []

    for idx, w in enumerate(words):
        if cur and w.speaker and cur[-1].speaker and w.speaker != cur[-1].speaker:
            chunks.append(cur)
            cur = [w]
            continue

        cur.append(w)
        cur_dur = w.end - cur[0].start
        is_last = idx == len(words) - 1
        ends_sentence = w.word.rstrip('"\'”’)]').endswith(_SENTENCE_END_CHARS)
        ends_clause = w.word.rstrip('"\'”’)]').endswith((",", ";", ":"))

        should_split = False
        if not is_last:
            if ends_sentence and cur_dur >= min_seg_sec:
                should_split = True
            elif cur_dur >= max_seg_sec and ends_clause:
                should_split = True
            elif cur_dur >= max_seg_sec + 2.0:
                should_split = True

        if should_split:
            chunks.append(cur)
            cur = []

    if cur:
        chunks.append(cur)

    segments: list[TranscriptSegment] = []
    for chunk in chunks:
        chunk_text = " ".join(cw.word for cw in chunk).strip()
        if not chunk_text:
            continue
        seg_start = round(chunk[0].start, 3)
        seg_end = round(max(seg_start, chunk[-1].end), 3)
        seg_spk = chunk[0].speaker or speaker
        segments.append(
            TranscriptSegment(
                id="S000",
                start=seg_start,
                end=seg_end,
                text=chunk_text,
                speaker=seg_spk,
                words=chunk,
            )
        )
    return segments


def _effective_confidence(
    confidence: float | None, raw_words: list[dict[str, Any]]
) -> float | None:
    if confidence is not None:
        return float(confidence)
    if raw_words:
        confs = [
            float(w["confidence"])
            for w in raw_words
            if isinstance(w, dict) and w.get("confidence") is not None
        ]
        if confs:
            return sum(confs) / len(confs)
    return None


def _is_low_confidence_noise(
    text: str,
    confidence: float | None,
    raw_words: list[dict[str, Any]],
    *,
    min_confidence: float | None = None,
    filter_hallucinations: bool = False,
) -> bool:
    """Return True if a segment is low-confidence filler, Whisper hallucination, or non-speech noise."""
    clean = (text or "").strip()
    if not clean or _NOISE_ONLY_RE.match(clean):
        return True
    if filter_hallucinations and _WHISPER_HALLUCINATION_RE.match(clean):
        return True
    eff_conf = _effective_confidence(confidence, raw_words)
    if min_confidence is not None and eff_conf is not None and eff_conf < min_confidence:
        return True
    if eff_conf is not None and eff_conf < 0.25 and len(clean.split()) <= 2:
        return True
    return False


def _extract_detected_language(channels: list[dict[str, Any]]) -> str:
    if not channels or not isinstance(channels[0], dict):
        return "und"
    ch0 = channels[0]
    direct = str(ch0.get("detected_language") or "").strip()
    if direct:
        return direct
    alts = ch0.get("alternatives") or []
    if alts and isinstance(alts[0], dict):
        langs = alts[0].get("languages") or []
        if langs and str(langs[0]).strip():
            return str(langs[0]).strip()
    return "und"


def _normalize_fallback_lang(raw_lang: str | None) -> str:
    valid = validate_nova3_language_hint(raw_lang)
    if valid:
        return valid
    cleaned = str(raw_lang or "").strip().lower()
    if cleaned and cleaned not in ("und", "auto", "none"):
        prefix = cleaned.split("-")[0]
        if prefix in NOVA3_MULTILINGUAL_LANGS:
            return prefix
    return "und"


def build_caption_fallback_transcript(
    captions: CoarseCaptionArtifact,
    *,
    meta: MetaArtifact | None = None,
) -> TranscriptArtifact | None:
    """Convert sanitized `01_captions.json` (e.g. concert lyrics) into `TranscriptArtifact` when Deepgram finds 0 speech."""
    segments: list[TranscriptSegment] = []
    for cue in captions.segments:
        clean = str(cue.text or "").strip()
        if not clean or _NOISE_ONLY_RE.match(clean):
            continue
        start = max(0.0, round(float(cue.start), 3))
        end = round(max(start + 0.1, float(cue.end)), 3)
        words = interpolate_words(clean, start, end, speaker=None)
        segments.append(
            TranscriptSegment(
                id=f"S{len(segments) + 1:03d}",
                start=start,
                end=end,
                text=clean,
                speaker=None,
                words=words,
            )
        )
    if not segments:
        return None
    lang = _normalize_fallback_lang(
        captions.language or (meta.detected_language if meta is not None else None)
    )
    return TranscriptArtifact(
        provider="caption_fallback",
        language=lang,
        stage="word_precise",
        segments=segments,
    )


def compute_audio_energy_windows(
    audio_path: Path,
    windows: list[tuple[float, float]],
    *,
    ffmpeg_bin: str = "ffmpeg",
) -> list[float] | None:
    """Compute fast per-window RMS loudness (dBFS) via a single 2kHz mono PCM ffmpeg pass (<1s)."""
    if not audio_path.is_file() or not windows:
        return None
    sample_rate = 2000
    try:
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-v",
                "error",
                "-i",
                str(audio_path),
                "-ac",
                "1",
                "-ar",
                str(sample_rate),
                "-f",
                "s16le",
                "pipe:1",
            ],
            capture_output=True,
            timeout=20,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            return None
        pcm = array.array("h")
        n_bytes = (len(proc.stdout) // 2) * 2
        pcm.frombytes(proc.stdout[:n_bytes])
        total_samples = len(pcm)
        if total_samples == 0:
            return None

        levels_db: list[float] = []
        for s_sec, e_sec in windows:
            i0 = max(0, min(total_samples, int(s_sec * sample_rate)))
            i1 = max(i0, min(total_samples, int(e_sec * sample_rate)))
            if i1 <= i0:
                levels_db.append(-96.0)
                continue
            chunk = pcm[i0:i1]
            mean_sq = sum(v * v for v in chunk) / float(len(chunk))
            if mean_sq <= 1e-6:
                levels_db.append(-96.0)
            else:
                rms = math.sqrt(mean_sq) / 32768.0
                levels_db.append(round(20.0 * math.log10(max(rms, 1e-5)), 1))
        return levels_db
    except Exception:
        return None


def build_visual_timeline_transcript(
    meta: MetaArtifact,
    *,
    audio_path: Path | None = None,
    ffmpeg_bin: str = "ffmpeg",
) -> TranscriptArtifact:
    """Build deterministic `[visual ...]` timeline windows for pure instrumental, silent, or mute videos.

    Bracketed marker text with `words=[]` gives Block 3 a complete timeline (`S001..SNNN`) enriched
    with `chapters`, `heatmap_peaks`, and lightweight `ffmpeg` audio energy peaks (`[visual quiet]`
    vs `[visual audio_peak]`), while Block 6 strips `[...]` so zero fake subtitles are burned in.
    """
    duration = max(1.0, float(meta.duration_sec or 0.0))
    step = max(6.0, duration / 120.0) if duration > 18.0 else max(3.0, duration / 4.0)
    chapters = meta.chapters or []
    peaks = meta.heatmap_peaks or []

    windows: list[tuple[float, float]] = []
    cursor = 0.0
    while cursor < duration - 0.05:
        seg_start = round(cursor, 3)
        seg_end = round(min(duration, cursor + step), 3)
        if duration - seg_end < 1.5:
            seg_end = round(duration, 3)
        windows.append((seg_start, max(seg_start + 0.1, seg_end)))
        if seg_end >= duration:
            break
        cursor = seg_end

    if not windows:
        windows = [(0.0, round(duration, 3))]

    energy_db = (
        compute_audio_energy_windows(audio_path, windows, ffmpeg_bin=ffmpeg_bin)
        if audio_path is not None
        else None
    )
    audible_dbs = sorted(db for db in (energy_db or []) if db > -45.0)
    if len(audible_dbs) >= 2:
        mid = len(audible_dbs) // 2
        baseline_db = (
            (audible_dbs[mid - 1] + audible_dbs[mid]) / 2.0
            if len(audible_dbs) % 2 == 0
            else audible_dbs[mid]
        )
        has_contrast = (audible_dbs[-1] - audible_dbs[0]) >= 4.0
        peak_threshold_db = (
            max(-28.0, baseline_db + 3.0) if has_contrast else 999.0
        )
    elif len(audible_dbs) == 1:
        peak_threshold_db = -28.0
    else:
        peak_threshold_db = 999.0

    segments: list[TranscriptSegment] = []
    for idx, (seg_start, seg_end) in enumerate(windows, start=1):
        matched_chap = next(
            (c for c in chapters if c.end_time > seg_start and c.start_time < seg_end),
            None,
        )
        matched_peak = next(
            (p for p in peaks if p.end_time > seg_start and p.start_time < seg_end),
            None,
        )
        seg_db = energy_db[idx - 1] if energy_db and idx - 1 < len(energy_db) else None
        is_quiet = seg_db is not None and seg_db <= -42.0
        is_audio_peak = seg_db is not None and not is_quiet and seg_db >= peak_threshold_db

        if matched_chap and matched_peak:
            label = f"[visual hotspot: {matched_chap.title[:48]}]"
        elif matched_chap and is_audio_peak:
            label = f"[visual audio_peak: {matched_chap.title[:44]}]"
        elif matched_chap and is_quiet:
            label = f"[visual quiet: {matched_chap.title[:48]}]"
        elif matched_chap:
            label = f"[visual: {matched_chap.title[:56]}]"
        elif matched_peak:
            label = f"[visual hotspot score={matched_peak.value:.2f}]"
        elif is_audio_peak:
            label = f"[visual audio_peak {seg_db:.0f}dB]"
        elif is_quiet:
            label = "[visual quiet]"
        else:
            label = "[visual segment]"

        segments.append(
            TranscriptSegment(
                id=f"S{idx:03d}",
                start=seg_start,
                end=seg_end,
                text=label,
                speaker=None,
                words=[],
            )
        )

    return TranscriptArtifact(
        provider="visual_timeline",
        language=_normalize_fallback_lang(meta.detected_language),
        stage="word_precise",
        segments=segments,
    )


def _parse_deepgram_payload_with_confidence(
    payload: dict[str, Any],
    *,
    min_confidence: float | None = None,
    filter_hallucinations: bool = False,
) -> tuple[TranscriptArtifact | None, float | None]:
    """Parse Deepgram `/v1/listen` payload, returning `(artifact_or_none, avg_confidence)`."""
    results = payload.get("results") or {}
    channels = results.get("channels") or []
    detected_lang = _extract_detected_language(channels)

    utterances = results.get("utterances") or []
    segments: list[TranscriptSegment] = []
    accepted_confs: list[float] = []

    if utterances:
        for utt in utterances:
            text = str(utt.get("transcript") or "").strip()
            raw_words = utt.get("words") or []
            conf_val = utt.get("confidence")
            eff_conf = _effective_confidence(
                float(conf_val) if conf_val is not None else None, raw_words
            )
            if _is_low_confidence_noise(
                text,
                eff_conf,
                raw_words,
                min_confidence=min_confidence,
                filter_hallucinations=filter_hallucinations,
            ):
                continue

            speaker_raw = utt.get("speaker")
            speaker = f"speaker_{speaker_raw}" if speaker_raw is not None else None
            words = _parse_deepgram_words(raw_words, default_speaker=speaker)
            start = max(0.0, float(utt.get("start", words[0].start if words else 0.0)))
            end = max(start, float(utt.get("end", words[-1].end if words else start)))

            split_segs = segment_utterance_by_sentences(
                words=words or interpolate_words(text, start, end, speaker=speaker),
                text=text,
                speaker=speaker,
                start=start,
                end=end,
            )
            if split_segs:
                segments.extend(split_segs)
                if eff_conf is not None:
                    accepted_confs.append(eff_conf)
    elif channels and isinstance(channels[0], dict):
        alts = channels[0].get("alternatives") or []
        if alts and isinstance(alts[0], dict):
            alt = alts[0]
            text = str(alt.get("transcript") or "").strip()
            raw_words = alt.get("words") or []
            conf_val = alt.get("confidence")
            eff_conf = _effective_confidence(
                float(conf_val) if conf_val is not None else None, raw_words
            )
            if text and not _is_low_confidence_noise(
                text,
                eff_conf,
                raw_words,
                min_confidence=min_confidence,
                filter_hallucinations=filter_hallucinations,
            ):
                words = _parse_deepgram_words(raw_words, default_speaker=None)
                if words and words[-1].end > words[0].start:
                    start = words[0].start
                    end = words[-1].end
                    speaker = words[0].speaker
                    split_segs = segment_utterance_by_sentences(
                        words=words,
                        text=text,
                        speaker=speaker,
                        start=start,
                        end=end,
                    )
                    if split_segs:
                        segments.extend(split_segs)
                        if eff_conf is not None:
                            accepted_confs.append(eff_conf)

    if not segments:
        return None, None

    numbered = [
        seg.model_copy(update={"id": f"S{idx:03d}"})
        for idx, seg in enumerate(segments, start=1)
    ]
    avg_conf = (
        round(sum(accepted_confs) / len(accepted_confs), 4) if accepted_confs else None
    )
    return (
        TranscriptArtifact(
            provider="deepgram",
            language=detected_lang,
            stage="word_precise",
            segments=numbered,
        ),
        avg_conf,
    )


def _parse_deepgram_payload_or_none(payload: dict[str, Any]) -> TranscriptArtifact | None:
    """Parse Deepgram `/v1/listen` payload, returning `None` when zero spoken segments exist."""
    parsed, _ = _parse_deepgram_payload_with_confidence(payload)
    return parsed


def parse_deepgram_response(
    payload: dict[str, Any], *, allow_empty: bool = False
) -> TranscriptArtifact:
    """Normalize Deepgram `/v1/listen` JSON into sentence-split `TranscriptArtifact` (`word_precise`)."""
    parsed = _parse_deepgram_payload_or_none(payload)
    if parsed is not None:
        return parsed
    if allow_empty:
        results = payload.get("results") or {}
        channels = results.get("channels") or []
        detected_lang = _extract_detected_language(channels)
        return TranscriptArtifact(
            provider="deepgram",
            language=detected_lang,
            stage="word_precise",
            segments=[
                TranscriptSegment(
                    id="S001",
                    start=0.0,
                    end=0.1,
                    text="[music]",
                    speaker=None,
                    words=[],
                )
            ],
        )
    raise RuntimeError("Deepgram returned an empty transcript")


def _parse_deepgram_words(
    raw_words: list[dict[str, Any]], *, default_speaker: str | None
) -> list[WordTimestamp]:
    parsed: list[WordTimestamp] = []
    for item in raw_words:
        if not isinstance(item, dict):
            continue
        token = str(item.get("punctuated_word") or item.get("word") or "").strip()
        if not token:
            continue
        raw_start = item.get("start")
        raw_end = item.get("end")
        if (
            raw_start is None
            or raw_end is None
            or isinstance(raw_start, bool)
            or isinstance(raw_end, bool)
        ):
            continue
        try:
            start_val = float(raw_start)
            end_val = float(raw_end)
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(start_val) and math.isfinite(end_val)):
            continue
        start = max(0.0, start_val)
        end = max(start, end_val)
        spk_raw = item.get("speaker")
        spk = f"speaker_{spk_raw}" if spk_raw is not None else default_speaker
        parsed.append(
            WordTimestamp(
                word=token,
                start=round(start, 3),
                end=round(end, 3),
                speaker=spk,
            )
        )
    return parsed


class LiveTranscriberAdapter(BlockAdapter):
    """Live Block 2 adapter: Audio-Always Deepgram `nova-3` via Cloud-to-Cloud R2 URL + Sentence Segmenter."""

    block_name = "transcriber"
    adapter_name = "deepgram_nova3_transcriber"
    description = (
        "Live Audio-Always transcriber: Deepgram nova-3 via Cloud-to-Cloud R2 Presigned URL "
        "(`diarize_model=latest`, language-agnostic) + Sentence-Boundary Segmenter"
    )
    mode = "live"
    required_artifacts = ("01_meta.json",)
    output_artifact = "02_transcript.json"

    def __init__(
        self,
        *,
        settings_provider: Callable[[], Settings] = get_settings,
        storage_provider: Callable[[Settings], StorageAdapter] | None = None,
        http_client_factory: Callable[[float], httpx.Client] | None = None,
    ) -> None:
        self.settings_provider = settings_provider
        self.storage_provider = storage_provider or create_storage_adapter
        self.http_client_factory = http_client_factory or (
            lambda timeout: httpx.Client(timeout=timeout, follow_redirects=True)
        )

    def _load_workspace_captions(
        self, ctx: BlockContext, meta: MetaArtifact
    ) -> CoarseCaptionArtifact | None:
        cap_rel = meta.caption_path or "01_captions.json"
        if not ctx.workspace.has_artifact(cap_rel):
            return None
        try:
            return ctx.workspace.read_json_artifact(cap_rel, CoarseCaptionArtifact)
        except Exception:
            return None

    def _select_whisper_or_official_caption(
        self,
        ctx: BlockContext,
        meta: MetaArtifact,
        nova_tx: TranscriptArtifact | None,
        whisper_tx: TranscriptArtifact | None,
        whisper_conf: float | None,
    ) -> TranscriptArtifact | None:
        """Choose richer Whisper transcript unless low-confidence Whisper should yield to official manual captions."""
        if _count_transcript_words(whisper_tx) <= _count_transcript_words(nova_tx):
            return nova_tx
        if (
            whisper_conf is not None
            and whisper_conf < WHISPER_PREFER_MANUAL_CAPTION_CONFIDENCE
        ):
            captions = self._load_workspace_captions(ctx, meta)
            if captions is not None and not captions.is_auto_generated:
                cap_tx = build_caption_fallback_transcript(captions, meta=meta)
                if cap_tx is not None:
                    return cap_tx
        return whisper_tx

    def _resolve_non_speech_fallback(
        self, ctx: BlockContext, meta: MetaArtifact
    ) -> TranscriptArtifact:
        """Graceful fallback when source media has no spoken dialogue (music, concert, silent/mute video)."""
        captions = self._load_workspace_captions(ctx, meta)
        if captions is not None:
            cap_tx = build_caption_fallback_transcript(captions, meta=meta)
            if cap_tx is not None:
                return cap_tx
        local_audio: Path | None = None
        if meta.audio_path and ctx.workspace.has_artifact(meta.audio_path):
            local_audio = ctx.workspace.resolve_artifact_path(meta.audio_path)
        return build_visual_timeline_transcript(meta, audio_path=local_audio)

    def run(self, ctx: BlockContext) -> TranscriptArtifact:
        cfg = self.settings_provider()
        meta = ctx.workspace.read_json_artifact("01_meta.json", MetaArtifact)

        # Genuinely mute video (0 audio streams detected in Block 1) -> skip STT cleanly
        if meta.audio_path is None:
            artifact = self._resolve_non_speech_fallback(ctx, meta)
            ctx.workspace.write_json_artifact(self.output_artifact, artifact)
            return artifact

        if not cfg.deepgram_api_key.strip():
            raise RuntimeError(
                "DEEPGRAM_API_KEY is not configured for Block 2 transcription. "
                "Set DEEPGRAM_API_KEY in .env."
            )

        audio_rel = meta.audio_path
        keyterms = list(ctx.job_config.keyterms) if ctx.job_config.keyterms else None
        used_detect_lang = validate_nova3_language_hint(meta.detected_language) is None

        # Cloud-to-Cloud R2 Presigned URL when STORAGE_BACKEND=r2 (0 bytes media over VPS)
        if cfg.storage_backend == "r2":
            storage = self.storage_provider(cfg)
            presigned_url = storage.get_presigned_download_url(ctx.job_id, audio_rel)
            if not presigned_url:
                raise FileNotFoundError(
                    f"Could not generate presigned R2 URL for '{ctx.job_id}/{audio_rel}'"
                )
            artifact = self._call_deepgram_url_or_none(
                presigned_url,
                cfg,
                language_hint=meta.detected_language,
                keyterms=keyterms,
            )
            if artifact is None and used_detect_lang:
                artifact = self._call_deepgram_url_or_none(
                    presigned_url,
                    cfg,
                    language_hint=None,
                    keyterms=keyterms,
                    force_multi=True,
                )
            # Tier 2: Deepgram hosted `whisper-large` vocal/music/heavy-BGM rescue (with confidence guard)
            if _is_suspiciously_sparse(artifact, meta.duration_sec):
                whisper_tx, whisper_conf = self._try_whisper_rescue_url(presigned_url, cfg)
                artifact = self._select_whisper_or_official_caption(
                    ctx, meta, artifact, whisper_tx, whisper_conf
                )
        else:
            if not ctx.workspace.has_artifact(audio_rel):
                raise FileNotFoundError(
                    f"Block 2 requires audio artifact '{audio_rel}' for Audio-Always transcription"
                )
            audio_file = ctx.workspace.resolve_artifact_path(audio_rel)
            artifact = self._call_deepgram_file_or_none(
                audio_file,
                cfg,
                language_hint=meta.detected_language,
                keyterms=keyterms,
            )
            if artifact is None and used_detect_lang:
                artifact = self._call_deepgram_file_or_none(
                    audio_file,
                    cfg,
                    language_hint=None,
                    keyterms=keyterms,
                    force_multi=True,
                )
            # Tier 2: Deepgram hosted `whisper-large` vocal/music/heavy-BGM rescue (with confidence guard)
            if _is_suspiciously_sparse(artifact, meta.duration_sec):
                whisper_tx, whisper_conf = self._try_whisper_rescue_file(audio_file, cfg)
                artifact = self._select_whisper_or_official_caption(
                    ctx, meta, artifact, whisper_tx, whisper_conf
                )

        if artifact is None:
            artifact = self._resolve_non_speech_fallback(ctx, meta)

        ctx.workspace.write_json_artifact(self.output_artifact, artifact)
        return artifact

    def transcribe_audio_file(
        self,
        audio_path: Path,
        *,
        language_hint: str | None = None,
        keyterms: list[str] | None = None,
    ) -> TranscriptArtifact:
        """Transcribe a local audio file via Deepgram `nova-3`."""
        cfg = self.settings_provider()
        if not cfg.deepgram_api_key.strip():
            raise RuntimeError(
                "DEEPGRAM_API_KEY is not configured for Block 2 transcription. "
                "Set DEEPGRAM_API_KEY in .env."
            )
        parsed = self._call_deepgram_file_or_none(
            audio_path,
            cfg,
            language_hint=language_hint,
            keyterms=keyterms,
        )
        if parsed is None:
            raise RuntimeError("Deepgram returned an empty transcript")
        return parsed

    def _call_deepgram_file_or_none(
        self,
        audio_path: Path,
        cfg: Settings,
        *,
        language_hint: str | None = None,
        keyterms: list[str] | None = None,
        force_multi: bool = False,
    ) -> TranscriptArtifact | None:
        url = build_deepgram_listen_url(
            language_hint=language_hint,
            keyterms=keyterms,
            force_multi=force_multi,
        )
        content_type = "video/mp4" if audio_path.suffix.lower() == ".mp4" else "audio/mpeg"
        headers = {
            "Authorization": f"Token {cfg.deepgram_api_key.strip()}",
            "Content-Type": content_type,
        }
        audio_bytes = audio_path.read_bytes()
        with self.http_client_factory(float(cfg.transcriber_timeout_sec)) as client:
            resp = client.post(url, headers=headers, content=audio_bytes)
            resp.raise_for_status()
            return _parse_deepgram_payload_or_none(resp.json())

    def _call_deepgram_url_or_none(
        self,
        media_url: str,
        cfg: Settings,
        *,
        language_hint: str | None = None,
        keyterms: list[str] | None = None,
        force_multi: bool = False,
    ) -> TranscriptArtifact | None:
        url = build_deepgram_listen_url(
            language_hint=language_hint,
            keyterms=keyterms,
            force_multi=force_multi,
        )
        headers = {
            "Authorization": f"Token {cfg.deepgram_api_key.strip()}",
            "Content-Type": "application/json",
        }
        with self.http_client_factory(float(cfg.transcriber_timeout_sec)) as client:
            resp = client.post(url, headers=headers, json={"url": media_url})
            resp.raise_for_status()
            return _parse_deepgram_payload_or_none(resp.json())

    def _try_whisper_rescue_url(
        self, media_url: str, cfg: Settings
    ) -> tuple[TranscriptArtifact | None, float | None]:
        url = build_deepgram_whisper_url()
        headers = {
            "Authorization": f"Token {cfg.deepgram_api_key.strip()}",
            "Content-Type": "application/json",
        }
        try:
            with self.http_client_factory(float(cfg.transcriber_timeout_sec)) as client:
                resp = client.post(url, headers=headers, json={"url": media_url})
                resp.raise_for_status()
                parsed, avg_conf = _parse_deepgram_payload_with_confidence(
                    resp.json(),
                    min_confidence=WHISPER_MIN_SEG_CONFIDENCE,
                    filter_hallucinations=True,
                )
                return (
                    (
                        parsed.model_copy(update={"provider": "deepgram_whisper"})
                        if parsed is not None
                        else None
                    ),
                    avg_conf,
                )
        except Exception:
            return None, None

    def _try_whisper_rescue_file(
        self, audio_path: Path, cfg: Settings
    ) -> tuple[TranscriptArtifact | None, float | None]:
        url = build_deepgram_whisper_url()
        content_type = "video/mp4" if audio_path.suffix.lower() == ".mp4" else "audio/mpeg"
        headers = {
            "Authorization": f"Token {cfg.deepgram_api_key.strip()}",
            "Content-Type": content_type,
        }
        try:
            audio_bytes = audio_path.read_bytes()
            with self.http_client_factory(float(cfg.transcriber_timeout_sec)) as client:
                resp = client.post(url, headers=headers, content=audio_bytes)
                resp.raise_for_status()
                parsed, avg_conf = _parse_deepgram_payload_with_confidence(
                    resp.json(),
                    min_confidence=WHISPER_MIN_SEG_CONFIDENCE,
                    filter_hallucinations=True,
                )
                return (
                    (
                        parsed.model_copy(update={"provider": "deepgram_whisper"})
                        if parsed is not None
                        else None
                    ),
                    avg_conf,
                )
        except Exception:
            return None, None
