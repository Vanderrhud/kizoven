"""Live Block 3 (`curator`) adapter: Provider-Neutral Editorial Curator, Probe-First Dynamic Ranges, & Jump-Cut `spans`."""

from __future__ import annotations

import math
import time
from typing import Any, Callable

import httpx

from app.tools.clipper.blocks.base import BlockAdapter, BlockContext
from app.platform.config import Settings, get_settings
from app.platform.llm.adapter import LLMTarget, ResilientLLMRouter, extract_json_dict
from app.tools.clipper.contracts.schemas import (
    ClipCandidate,
    ClipSpan,
    ClipsPlanArtifact,
    CoarseCaptionArtifact,
    FramingMode,
    MetaArtifact,
    TranscriptArtifact,
    TranscriptSegment,
    total_spans_duration,
)

# Modular angle presets (content-agnostic & language-agnostic)
ANGLE_PRESETS: dict[str, str] = {
    "auto_viral": (
        "Angle preset (auto_viral): Balance compelling 3-second hooks, emotional or narrative tension, "
        "memorable peaks, and complete story arcs."
    ),
    "controversy": (
        "Angle preset (controversy): Prioritize bold hot takes, debates, strong contrasts, "
        "and candid moments that spark high viewer discussion."
    ),
    "education": (
        "Angle preset (education): Prioritize concrete numbers, frameworks, step-by-step explanations, "
        "case studies, and actionable takeaways."
    ),
    "comedy": (
        "Angle preset (comedy): Prioritize funny moments, sharp banter, timing, relatable absurdity, "
        "and strong comedic punchlines."
    ),
}

ANTI_OVERLAP_RATIO_THRESHOLD = 0.25  # Drop lower-scored candidate if overlap > 25% of its duration
LONG_VIDEO_WINDOW_THRESHOLD_SEC = 2400.0  # 40 minutes
DEFAULT_TIME_WINDOW_SEC = 1200.0  # 20-minute structured windows
RESERVE_POOL_EXTRA_CLIPS = 2
MIN_MULTI_SPAN_DURATION_SEC = 10.0
MAX_SPANS_PER_CLIP = 2
NATURAL_PAUSE_GAP_SEC = 0.45
TIGHT_CONTINUATION_GAP_SEC = 0.35
SENTENCE_END_PUNCT = (".", "!", "?", "…")
CONTINUATION_STARTERS = frozenset({
    "karena", "tapi", "tetapi", "jadi", "terus", "lalu", "dan", "atau", "yang",
    "padahal", "makanya", "soalnya", "biar", "supaya", "kalau",
    "and", "but", "so", "because", "or", "which", "that", "then", "however",
})
CONTINUATION_ENDERS = CONTINUATION_STARTERS | {
    "di", "ke", "dari", "untuk", "to", "of", "in", "for", "with",
}
LEADING_CONTEXT_HEADER = "=== LEADING NEIGHBOR CONTEXT (optional for boundary-crossing highlights) ==="
TRAILING_CONTEXT_HEADER = "=== TRAILING NEIGHBOR CONTEXT (optional for boundary-crossing highlights) ==="


def compute_hard_ceiling_sec(max_clip_sec: float) -> float:
    """Compute proportional hard duration ceiling (`max_clip_sec + min(15.0, max_clip_sec * 0.20)`)."""
    safe_max = max(5.0, float(max_clip_sec))
    return round(safe_max + min(15.0, safe_max * 0.20), 3)


def compute_dynamic_clip_ranges(
    duration_sec: float,
    min_clip_sec: float = 30.0,
    max_clip_sec: float = 75.0,
) -> list[dict[str, Any]]:
    """Compute proportional clip-count range options (`min_clips..max_clips`) purely from source duration."""
    safe_dur = max(10.0, float(duration_sec or 0.0))
    avg_clip = max(10.0, (float(min_clip_sec) + float(max_clip_sec)) / 2.0)
    capacity = max(1.0, safe_dur / avg_clip)

    specs = [
        ("focused", "Focused", 0.20, 0.35),
        ("balanced", "Balanced", 0.35, 0.55),
        ("comprehensive", "Comprehensive", 0.55, 0.85),
    ]
    options: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()

    for key, label_prefix, low_ratio, high_ratio in specs:
        low_c = max(1, min(100, int(round(capacity * low_ratio))))
        high_c = max(low_c, min(100, int(round(capacity * high_ratio))))
        if high_c == low_c and high_c < 100 and capacity >= 2.0:
            high_c = min(100, low_c + 1)
        pair = (low_c, high_c)
        if pair in seen:
            continue
        seen.add(pair)
        options.append(
            {
                "id": key,
                "min_clips": low_c,
                "max_clips": high_c,
                "label": f"{label_prefix} ({low_c}–{high_c} clips)",
                "recommended": key == "balanced",
            }
        )

    if not options:
        options.append(
            {
                "id": "balanced",
                "min_clips": 1,
                "max_clips": 2,
                "label": "Balanced (1–2 clips)",
                "recommended": True,
            }
        )
    elif not any(o["recommended"] for o in options):
        options[min(1, len(options) - 1)]["recommended"] = True

    return options


def default_dynamic_clip_range(
    duration_sec: float,
    min_clip_sec: float = 30.0,
    max_clip_sec: float = 75.0,
) -> tuple[int, int]:
    """Return the recommended balanced `(min_clips, max_clips)` tuple for `duration_sec`."""
    options = compute_dynamic_clip_ranges(duration_sec, min_clip_sec, max_clip_sec)
    rec = next((o for o in options if o.get("recommended")), options[0])
    return int(rec["min_clips"]), int(rec["max_clips"])


def build_system_prompt(
    *,
    transcript_language: str = "und",
    output_language: str = "auto",
    angle_preset: str = "auto_viral",
    custom_brief: str = "",
    min_clip_sec: float = 30.0,
    max_clip_sec: float = 75.0,
    min_clips: int = 1,
    max_clips: int = 5,
    reserve_target_clips: int | None = None,
    transcript_provider: str = "deepgram",
) -> str:
    """Build a language- and content-agnostic guiding editorial prompt (`ADR-012` / `ADR-015`)."""
    angle_note = ANGLE_PRESETS.get(angle_preset, ANGLE_PRESETS["auto_viral"])
    hard_ceiling = compute_hard_ceiling_sec(max_clip_sec)
    min_acceptable = max(5.0, float(min_clip_sec) * 0.8)
    eff_request_max = max(max_clips, int(reserve_target_clips or max_clips))
    if eff_request_max > max_clips:
        clip_count_directive = (
            f"curate between {min_clips} and {max_clips} primary highlight clips plus up to "
            f"{eff_request_max - max_clips} ranked backup candidate(s) (up to {eff_request_max} total distinct clips)"
        )
        coverage_directive = (
            f"Select between {min_clips} and {eff_request_max} distinct, non-overlapping clips "
            f"(ranked highest virality_score first so top {max_clips} are primary and extras serve as backups)."
        )
    else:
        clip_count_directive = (
            f"curate between {min_clips} and {max_clips} genuinely compelling, high-retention highlight clips"
        )
        coverage_directive = f"Select between {min_clips} and {max_clips} distinct, non-overlapping clips."

    if output_language and output_language.lower() != "auto":
        lang_directive = (
            f"Write `title`, `hook`, `reason`, and `social_caption` in natural {output_language}."
        )
    elif transcript_language and transcript_language.lower() not in ("", "und", "auto"):
        lang_directive = (
            f"Write `title`, `hook`, `reason`, and `social_caption` in the native language of the transcript (`{transcript_language}`)."
        )
    else:
        lang_directive = (
            "Write `title`, `hook`, `reason`, and `social_caption` in the same language as the transcript (or the video title if no speech is present)."
        )

    brief_block = (
        f"\nCustom Brief: {custom_brief.strip()}"
        if custom_brief and custom_brief.strip()
        else ""
    )

    mixed_language_note = (
        "Preserve natural mixed-language phrasing in `title` and `hook` without forcing translation."
        if not output_language or output_language.lower() == "auto"
        else "Keep the phrasing natural within the requested output language."
    )
    mode_note = ""
    if transcript_provider == "visual_timeline":
        mode_note = (
            "\n9. Non-Speech / Visual-Only Media Mode: This video has no spoken dialogue (silent, instrumental, or visual B-roll). "
            "Use the `[visual ...]` timeline segment IDs together with `heatmap_peaks`, `chapters`, title, and description to select the strongest moments; "
            "strongly prioritize `[visual audio_peak]` and `[visual hotspot]` segments and avoid `[visual quiet]` stretches."
        )
    elif transcript_provider == "caption_fallback":
        mode_note = (
            "\n9. Music / Lyric Captions Mode: The transcript contains lyrics/captions from a music or performance video. "
            "Prioritize iconic chorus/bridge peaks, emotional highlights, and `heatmap_peaks`."
        )

    return f"""You are an expert short-form video editor for TikTok, Instagram Reels, and YouTube Shorts.
Given source context (`01_meta.json`, optional `01_captions.json`) and a numbered transcript with segment IDs ([S001], [S002], ...) and neutral speaker labels ([speaker_0], [speaker_1], ...), {clip_count_directive}.

Editorial Guidance (Story-First, Content-Agnostic, & 1-Span Default):
1. Reference ONLY existing segment IDs from the transcript. Strongly prefer a single contiguous span (`1` span per clip) so stories flow naturally without jarring jump-cuts; for long stories, focus on the strongest climax rather than stitching fragments. Use multi-span `spans` ONLY to skip sponsor reads or long dead-air in the middle (at most {MAX_SPANS_PER_CLIP} spans per clip, and every span MUST be at least {MIN_MULTI_SPAN_DURATION_SEC:.0f}s long).
2. Story-First Duration: Aim for {min_clip_sec:.0f}–{max_clip_sec:.0f} seconds per clip (acceptable floor {min_acceptable:.0f}s, hard ceiling {hard_ceiling:.0f}s). Calculate actual clip duration directly from transcript timestamps (`end_sec - start_sec`), NOT by counting lines or segment IDs — fast-paced dialogue can require 15–45+ consecutive segments to reach {min_clip_sec:.0f}s. Prioritize complete narrative arcs and finished sentences over cutting off a payoff mid-thought.
3. Quality & Coverage: Use provided `chapters` and `heatmap_peaks` (*Most Replayed* audience retention signals) when available to spot high-energy moments across the whole video. {coverage_directive}
4. Strong Opening: Start on a clear hook (bold claim, emotional peak, surprising fact, conflict, or intriguing setup).
5. {lang_directive}
6. Optional `suggested_framing`: set `"fit_blur"` when the moment relies on wide visual context (slides, charts, screen demos, wide stage/gameplay) or `"single_smart"` when focused on speaking faces.
7. Include `reason`, `social_caption`, 3-5 `hashtags`, and 1-3 English `broll_queries` per clip.
8. For mixed Indonesian and English speech, open on a clean hook at a sentence boundary, speech pause, or speaker turn. Close complete clauses even when STT punctuation is sparse. {mixed_language_note}{mode_note}

{angle_note}{brief_block}

Output strictly valid JSON matching this schema:
{{
  "clips": [
    {{
      "title": "Short, punchy clip title",
      "hook": "Opening 3-second hook line",
      "virality_score": 88,
      "spans": [
        {{"start_segment_id": "S001", "end_segment_id": "S018"}}
      ],
      "suggested_framing": "single_smart",
      "reason": "Why this moment has high retention and viral appeal",
      "social_caption": "Engaging caption ready for TikTok/Reels/Shorts",
      "hashtags": ["#shorts", "#viral", "#highlights"],
      "broll_queries": ["crowd reaction", "chart visualization"]
    }}
  ]
}}"""


def compute_segment_density_hint(
    transcript: TranscriptArtifact,
    min_clip_sec: float,
    max_clip_sec: float,
) -> str:
    """Estimate consecutive transcript segments needed to hit target clip durations."""
    if not transcript.segments:
        return ""
    if len(transcript.segments) >= 2:
        total_span = max(0.5, transcript.segments[-1].end - transcript.segments[0].start)
        avg_step = max(0.5, total_span / len(transcript.segments))
    else:
        avg_step = max(0.5, transcript.segments[0].end - transcript.segments[0].start)
    approx_min_segs = max(1, math.ceil(float(min_clip_sec) / avg_step))
    approx_max_segs = max(approx_min_segs, int(round(float(max_clip_sec) / avg_step)))
    return (
        f"Transcript pacing note: average segment span is ~{avg_step:.1f}s, so a "
        f"{min_clip_sec:.0f}–{max_clip_sec:.0f}s clip typically spans roughly "
        f"{approx_min_segs}–{approx_max_segs} consecutive segments. Verify "
        f"(end_sec - start_sec) directly from the segment timestamps."
    )


def _fmt_mmss(sec: float) -> str:
    total = max(0, int(round(sec)))
    mins, rem = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours:02d}:{mins:02d}:{rem:02d}"
    return f"{mins:02d}:{rem:02d}"


def format_metadata_context(
    meta: MetaArtifact | None,
    captions: CoarseCaptionArtifact | None = None,
    *,
    max_caption_chars: int = 4000,
) -> str:
    """Format `01_meta.json` and optional `01_captions.json` context for Block 3."""
    parts: list[str] = []
    if meta is not None:
        meta_lines = [
            f"Title: {meta.title}",
            f"Duration: {meta.duration_sec:.1f}s ({_fmt_mmss(meta.duration_sec)})",
        ]
        if meta.channel:
            meta_lines.append(f"Channel/Creator: {meta.channel}")
        if meta.description_summary:
            meta_lines.append(f"Description Summary: {meta.description_summary}")
        if meta.chapters:
            chap_str = "; ".join(
                f"{_fmt_mmss(c.start_time)}-{_fmt_mmss(c.end_time)} {c.title}"
                for c in meta.chapters[:25]
            )
            meta_lines.append(f"Chapters: {chap_str}")
        if meta.heatmap_peaks:
            peak_str = ", ".join(
                f"{_fmt_mmss(p.start_time)}-{_fmt_mmss(p.end_time)} (score={p.value:.2f})"
                for p in meta.heatmap_peaks[:20]
            )
            meta_lines.append(f"Audience Retention Hotspots (heatmap_peaks): {peak_str}")
        parts.append("=== SOURCE METADATA ===\n" + "\n".join(meta_lines))

    if captions is not None and captions.segments:
        cap_lines: list[str] = []
        used = 0
        for cue in captions.segments:
            line = f"[{_fmt_mmss(cue.start)}] {cue.text}"
            if used + len(line) + 1 > max_caption_chars:
                break
            cap_lines.append(line)
            used += len(line) + 1
        if cap_lines:
            parts.append(
                "=== NATIVE CAPTION CONTEXT (Reference) ===\n" + "\n".join(cap_lines)
            )
    return "\n\n".join(parts)


def _format_transcript_segment(seg: TranscriptSegment) -> str:
    speaker = f" [{seg.speaker}]" if seg.speaker else ""
    return f"[{seg.id}] ({seg.start:.1f}s-{seg.end:.1f}s){speaker}: {seg.text}"


def format_compact_transcript(
    transcript: TranscriptArtifact,
    *,
    max_chars: int = 250000,
    meta: MetaArtifact | None = None,
    window_sec: float = DEFAULT_TIME_WINDOW_SEC,
) -> str:
    """Format segments compactly, adding `=== TIME WINDOW k ===` sections for long videos (`> 40 min`)."""
    total_dur = (
        meta.duration_sec
        if meta is not None and meta.duration_sec > 0
        else (transcript.segments[-1].end if transcript.segments else 0.0)
    )
    use_windows = total_dur > LONG_VIDEO_WINDOW_THRESHOLD_SEC
    peaks = meta.heatmap_peaks if meta is not None else []
    chapters = meta.chapters if meta is not None else []

    lines: list[str] = []
    total = 0
    current_win = -1

    for seg in transcript.segments:
        if use_windows:
            win_idx = int(seg.start // max(60.0, window_sec))
            if win_idx != current_win:
                current_win = win_idx
                w_start = win_idx * window_sec
                w_end = min(total_dur, (win_idx + 1) * window_sec)
                win_peaks = [
                    p for p in peaks if p.end_time > w_start and p.start_time < w_end
                ]
                win_chaps = [
                    c for c in chapters if c.end_time > w_start and c.start_time < w_end
                ]
                annotations: list[str] = []
                if win_chaps:
                    annotations.append(
                        "Chapters: " + ", ".join(c.title for c in win_chaps[:4])
                    )
                if win_peaks:
                    annotations.append(
                        "Hotspots: "
                        + ", ".join(f"{_fmt_mmss(p.start_time)}({p.value:.2f})" for p in win_peaks[:5])
                    )
                ann_suffix = f" | {' ; '.join(annotations)}" if annotations else ""
                header = f"=== TIME WINDOW {win_idx + 1} ({_fmt_mmss(w_start)} - {_fmt_mmss(w_end)}){ann_suffix} ==="
                if lines and total + len(header) + 1 > max_chars:
                    break
                lines.append(header)
                total += len(header) + 1

        line = _format_transcript_segment(seg)
        if lines and total + len(line) + 1 > max_chars:
            break
        lines.append(line)
        total += len(line) + 1
    return "\n".join(lines)


def build_overlapping_transcript_chunks(
    segments: list[TranscriptSegment],
    *,
    max_chunk_chars: int,
    overlap_sec: float,
    overlap_max_chars: int,
) -> list[str]:
    """Render bounded primary chunks with optional context from their immediate neighbors."""
    if not segments:
        return []

    lines = [_format_transcript_segment(seg) for seg in segments]
    line_costs = [len(line) + 1 for line in lines]
    digits = len(str(len(segments)))
    primary_header_cost = len(f"=== PRIMARY CHUNK {'9' * digits}/{'9' * digits} ===\n")
    # Reserve at most 20% of the text budget for both sets of neighbor rows.
    side_budget = min(max(0, overlap_max_chars), max_chunk_chars // 10)
    context_header_cost = len(LEADING_CONTEXT_HEADER) + len(TRAILING_CONTEXT_HEADER) + 2
    primary_budget = max_chunk_chars - primary_header_cost
    if (
        overlap_sec > 0
        and side_budget >= min(line_costs)
        and primary_budget - context_header_cost - 2 * side_budget >= min(line_costs)
    ):
        primary_budget -= context_header_cost + 2 * side_budget
    else:
        side_budget = 0

    ranges: list[tuple[int, int]] = []
    start = 0
    used = 0
    for index, cost in enumerate(line_costs):
        if index > start and used + cost > primary_budget:
            ranges.append((start, index))
            start, used = index, 0
        used += cost
    ranges.append((start, len(lines)))

    def collect_context(indices: range, *, edge: float, leading: bool) -> list[str]:
        context: list[str] = []
        remaining = side_budget
        for index in indices:
            segment = segments[index]
            distance = edge - segment.start if leading else segment.end - edge
            if distance > overlap_sec or line_costs[index] > remaining:
                break
            context.append(lines[index])
            remaining -= line_costs[index]
        if leading:
            context.reverse()
        return context

    prompts: list[str] = []
    for index, (start, end) in enumerate(ranges):
        header = f"=== PRIMARY CHUNK {index + 1}/{len(ranges)} ==="
        if len(header) + 1 + len(f"[{segments[start].id}]") > max_chunk_chars:
            # Spend very small budgets on the segment itself when the label will not fit.
            prompts.append(lines[start][:max(0, max_chunk_chars)])
            continue
        leading_context = (
            collect_context(
                range(start - 1, ranges[index - 1][0] - 1, -1),
                edge=segments[start].start,
                leading=True,
            )
            if index else []
        )
        trailing_context = (
            collect_context(
                range(end, ranges[index + 1][1]),
                edge=segments[end - 1].end,
                leading=False,
            )
            if index + 1 < len(ranges) else []
        )
        leading_parts = [LEADING_CONTEXT_HEADER, *leading_context] if leading_context else []
        trailing_parts = [TRAILING_CONTEXT_HEADER, *trailing_context] if trailing_context else []
        # A single oversized segment still gets a primary slot and keeps its ID.
        overhead = sum(len(part) + 1 for part in [*leading_parts, header, *trailing_parts])
        primary = "\n".join(lines[start:end])[:max_chunk_chars - overhead]
        prompts.append("\n".join([*leading_parts, header, primary, *trailing_parts]))
    return prompts


_extract_json_dict = extract_json_dict


def _merge_time_intervals(
    intervals: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Sort and merge overlapping or touching positive-length `(start, end)` intervals."""
    valid = sorted(
        ((float(s), float(e)) for s, e in intervals if e > s),
        key=lambda pair: (pair[0], pair[1]),
    )
    if not valid:
        return []
    merged: list[tuple[float, float]] = [valid[0]]
    for s, e in valid[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return merged


def _intervals_duration(intervals: list[tuple[float, float]]) -> float:
    """Return total duration across a list of intervals."""
    return sum(max(0.0, e - s) for s, e in intervals)


def _intervals_overlap_duration(
    intervals_a: list[tuple[float, float]],
    intervals_b: list[tuple[float, float]],
) -> float:
    """Compute exact intersection length of two sorted disjoint interval lists."""
    overlap = 0.0
    i = 0
    j = 0
    while i < len(intervals_a) and j < len(intervals_b):
        a_s, a_e = intervals_a[i]
        b_s, b_e = intervals_b[j]
        inter = min(a_e, b_e) - max(a_s, b_s)
        if inter > 0.0:
            overlap += inter
        if a_e <= b_e:
            i += 1
        else:
            j += 1
    return overlap


def _entry_span_intervals(entry: dict[str, Any]) -> list[tuple[float, float]]:
    """Extract sorted disjoint `(start, end)` span intervals from a clip entry."""
    spans = entry.get("spans")
    if isinstance(spans, list) and spans:
        return _merge_time_intervals([(sp.start, sp.end) for sp in spans])
    return _merge_time_intervals([(float(entry["start"]), float(entry["end"]))])


def _overlaps_existing(
    candidate: dict[str, Any],
    accepted_items: list[dict[str, Any]],
    *,
    threshold: float = ANTI_OVERLAP_RATIO_THRESHOLD,
) -> bool:
    """Return True if candidate's actual span union overlaps > `threshold` (25%) with accepted clips' span unions."""
    if not accepted_items:
        return False
    cand_intervals = _entry_span_intervals(candidate)
    if not cand_intervals:
        return False
    cand_dur = max(0.1, round(_intervals_duration(cand_intervals), 6))
    accepted_union = _merge_time_intervals(
        [iv for acc in accepted_items for iv in _entry_span_intervals(acc)]
    )
    if not accepted_union:
        return False
    overlap = round(_intervals_overlap_duration(cand_intervals, accepted_union), 6)
    return (overlap / cand_dur) > threshold


def _merge_overlapping_spans(
    spans: list[ClipSpan],
    seg_by_id: dict[str, tuple[int, TranscriptSegment]],
    segments: list[TranscriptSegment],
) -> list[ClipSpan]:
    """Merge overlapping, touching, or duplicate-segment candidate spans before duration checks."""
    if len(spans) <= 1:
        return [sp.model_copy(deep=True) for sp in spans]

    indexed: list[tuple[float, float, int, int]] = []
    for sp in spans:
        indices = [seg_by_id[sid][0] for sid in sp.segment_ids if sid in seg_by_id]
        if not indices:
            continue
        indexed.append((float(sp.start), float(sp.end), min(indices), max(indices)))
    if not indexed:
        return []

    indexed.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    merged_raw: list[tuple[float, float, int, int]] = [indexed[0]]
    for s_start, s_end, s_low, s_high in indexed[1:]:
        p_start, p_end, p_low, p_high = merged_raw[-1]
        if s_start <= p_end or s_low <= p_high:
            merged_raw[-1] = (
                min(p_start, s_start),
                max(p_end, s_end),
                min(p_low, s_low),
                max(p_high, s_high),
            )
        else:
            merged_raw.append((s_start, s_end, s_low, s_high))

    merged: list[ClipSpan] = []
    for m_start, m_end, m_low, m_high in merged_raw:
        matched = segments[m_low : m_high + 1]
        if not matched:
            continue
        s_sec = round(m_start, 3)
        e_sec = round(max(s_sec + 0.5, m_end), 3)
        merged.append(
            ClipSpan(
                start=s_sec,
                end=e_sec,
                segment_ids=[seg.id for seg in matched],
            )
        )
    return merged


def _resolve_span_entry(
    span_obj: dict[str, Any],
    seg_by_id: dict[str, tuple[int, TranscriptSegment]],
    segments: list[TranscriptSegment],
) -> ClipSpan | None:
    start_id = str(span_obj.get("start_segment_id") or "").strip()
    end_id = str(span_obj.get("end_segment_id") or "").strip()
    seg_ids = span_obj.get("segment_ids")

    if not start_id and isinstance(seg_ids, list) and seg_ids:
        start_id = str(seg_ids[0]).strip()
        end_id = str(seg_ids[-1]).strip()
    if start_id and not end_id:
        end_id = start_id
    if start_id not in seg_by_id or end_id not in seg_by_id:
        return None

    idx_a, _ = seg_by_id[start_id]
    idx_b, _ = seg_by_id[end_id]
    low_idx, high_idx = min(idx_a, idx_b), max(idx_a, idx_b)
    matched = segments[low_idx : high_idx + 1]
    if not matched:
        return None
    s_sec = round(matched[0].start, 3)
    e_sec = round(max(s_sec + 0.5, matched[-1].end), 3)
    return ClipSpan(start=s_sec, end=e_sec, segment_ids=[s.id for s in matched])


def _rebuild_span_from_ids(
    seg_ids: list[str],
    seg_by_id: dict[str, tuple[int, TranscriptSegment]],
) -> ClipSpan | None:
    matched = [seg_by_id[sid][1] for sid in seg_ids if sid in seg_by_id]
    if not matched:
        return None
    s_sec = round(matched[0].start, 3)
    e_sec = round(max(s_sec + 0.5, matched[-1].end), 3)
    return ClipSpan(start=s_sec, end=e_sec, segment_ids=[s.id for s in matched])


def _ends_sentence(segment: TranscriptSegment) -> bool:
    return segment.text.rstrip().rstrip("\"'”’)]}").endswith(SENTENCE_END_PUNCT)


def _speech_gap(before: TranscriptSegment, after: TranscriptSegment) -> float:
    return round(after.start - before.end, 6)


def _is_clean_boundary(segments: list[TranscriptSegment], after_index: int) -> bool:
    """Test the boundary immediately before the given segment index."""
    if after_index == 0 or after_index == len(segments):
        return True
    before, after = segments[after_index - 1], segments[after_index]
    return (
        _ends_sentence(before)
        or _speech_gap(before, after) >= NATURAL_PAUSE_GAP_SEC
        or bool(before.speaker and after.speaker and before.speaker != after.speaker)
    )


def _trim_spans_to_ceiling(
    spans: list[ClipSpan],
    segments: list[TranscriptSegment],
    seg_by_id: dict[str, tuple[int, TranscriptSegment]],
    *,
    min_acceptable: float,
    hard_ceiling: float,
) -> list[ClipSpan]:
    working = spans.copy()
    while working:
        last = working[-1]
        earlier = working[:-1]
        earlier_duration = total_spans_duration(earlier)
        first_index = seg_by_id[last.segment_ids[0]][0]
        last_index = seg_by_id[last.segment_ids[-1]][0]
        latest_fit = None
        for index in range(last_index, first_index - 1, -1):
            end = round(max(last.start + 0.5, segments[index].end), 3)
            duration = end - last.start
            if earlier_duration + duration > hard_ceiling:
                continue
            if earlier and duration < MIN_MULTI_SPAN_DURATION_SEC:
                break
            if index == last_index:
                return working
            if latest_fit is None:
                latest_fit = index
            if earlier_duration + duration < min_acceptable:
                break
            if _is_clean_boundary(segments, index + 1):
                latest_fit = index
                break
        if latest_fit is not None:
            trimmed = _rebuild_span_from_ids(
                [seg.id for seg in segments[first_index : latest_fit + 1]], seg_by_id
            )
            if trimmed is not None:
                return [*earlier, trimmed]
        working.pop()
    return working


def align_span_boundaries(
    spans: list[ClipSpan],
    transcript_segments: list[TranscriptSegment],
    seg_by_id: dict[str, tuple[int, TranscriptSegment]],
    *,
    min_acceptable: float,
    hard_ceiling: float | None,
) -> list[ClipSpan]:
    """Align incomplete speech boundaries within the clip's duration and jump-cut limits."""
    segments = transcript_segments
    working = spans.copy()
    if hard_ceiling is not None and total_spans_duration(working) > hard_ceiling:
        working = _trim_spans_to_ceiling(
            working, segments, seg_by_id,
            min_acceptable=min_acceptable, hard_ceiling=hard_ceiling,
        )

    def try_boundary(span_index: int, first: int, last: int, *, forward_start: bool = False) -> bool:
        matched = segments[first : last + 1]
        start = round(matched[0].start, 3)
        end = round(max(start + 0.5, matched[-1].end), 3)
        if span_index > 0 and start <= working[span_index - 1].end:
            return False
        if span_index + 1 < len(working) and end >= working[span_index + 1].start:
            return False
        if len(working) > 1 and end - start < MIN_MULTI_SPAN_DURATION_SEC:
            return False
        adjusted = ClipSpan(start=start, end=end, segment_ids=[seg.id for seg in matched])
        candidate = [*working[:span_index], adjusted, *working[span_index + 1:]]
        duration = total_spans_duration(candidate)
        if hard_ceiling is not None and duration > hard_ceiling:
            return False
        if duration < min_acceptable and (
            forward_start or total_spans_duration(working) >= min_acceptable
        ):
            return False
        working[span_index] = adjusted
        return True

    for span_index, span in enumerate(working):
        first = seg_by_id[span.segment_ids[0]][0]
        last = seg_by_id[span.segment_ids[-1]][0]
        if not _is_clean_boundary(segments, last + 1):
            before, after = segments[last], segments[last + 1]
            gap = _speech_gap(before, after)
            tail = before.text.rstrip().rstrip("\"'”’)]}")
            last_word = tail.rsplit(maxsplit=1)[-1].lower() if tail else ""
            dangling = tail.endswith((",", ";", ":", "—", "-")) or last_word in CONTINUATION_ENDERS
            if 0 <= gap < NATURAL_PAUSE_GAP_SEC and (before.speaker == after.speaker or dangling):
                for index in range(last + 1, min(last + 3, len(segments))):
                    if _speech_gap(segments[index - 1], segments[index]) < 0:
                        break
                    if _is_clean_boundary(segments, index + 1):
                        if try_boundary(span_index, first, index):
                            last = index
                        break

        if _is_clean_boundary(segments, first):
            continue
        before, after = segments[first - 1], segments[first]
        gap = _speech_gap(before, after)
        head = after.text.lstrip().lstrip("\"'“‘([{")
        first_word = head.split(maxsplit=1)[0].strip(",;:—-").lower() if head else ""
        if not (
            0 <= gap < TIGHT_CONTINUATION_GAP_SEC and before.speaker == after.speaker
            or 0 <= gap < NATURAL_PAUSE_GAP_SEC and first_word in CONTINUATION_STARTERS
        ):
            continue
        if first < last and _is_clean_boundary(segments, first + 1):
            if try_boundary(span_index, first + 1, last, forward_start=True):
                continue
        if _is_clean_boundary(segments, first - 1):
            try_boundary(span_index, first - 1, last)

    return working


def _normalize_candidate_spans(
    spans: list[ClipSpan],
    segments: list[TranscriptSegment],
    seg_by_id: dict[str, tuple[int, TranscriptSegment]],
    *,
    min_acceptable: float,
    hard_ceiling: float | None,
) -> list[ClipSpan]:
    """Apply multi-span editorial guardrails and align segment boundaries."""
    working = spans
    if len(working) > 1:
        working = [
            sp for sp in working if (sp.end - sp.start) >= MIN_MULTI_SPAN_DURATION_SEC
        ]
        if not working:
            return []
        if len(working) > MAX_SPANS_PER_CLIP:
            working = working[:MAX_SPANS_PER_CLIP]

    return align_span_boundaries(
        working, segments, seg_by_id,
        min_acceptable=min_acceptable, hard_ceiling=hard_ceiling,
    )


def _flatten_span_segment_ids(spans: list[ClipSpan]) -> list[str]:
    flat: list[str] = []
    seen: set[str] = set()
    for sp in spans:
        for sid in sp.segment_ids:
            if sid not in seen:
                seen.add(sid)
                flat.append(sid)
    return flat


def _classify_llm_candidates(
    raw_data: dict[str, Any],
    transcript: TranscriptArtifact,
    *,
    min_clip_sec: float | None = None,
    max_clip_sec: float | None = None,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[str],
    dict[str, tuple[int, TranscriptSegment]],
    float | None,
]:
    """Resolve raw LLM clips into strict-duration items, `>= 5s` short-fallback items, and summaries."""
    seg_by_id: dict[str, tuple[int, TranscriptSegment]] = {
        seg.id: (idx, seg) for idx, seg in enumerate(transcript.segments)
    }
    raw_clips = raw_data.get("clips")
    if not isinstance(raw_clips, list) or not raw_clips:
        raise ValueError("LLM JSON response contains no 'clips' entries")

    hard_ceiling = compute_hard_ceiling_sec(max_clip_sec) if max_clip_sec is not None else None
    min_acceptable = (
        max(5.0, float(min_clip_sec) * 0.8) if min_clip_sec is not None else 5.0
    )

    raw_resolved: list[dict[str, Any]] = []
    normalized_items: list[dict[str, Any]] = []
    short_fallback_items: list[dict[str, Any]] = []
    short_summaries: list[str] = []

    for item in raw_clips:
        if not isinstance(item, dict):
            continue

        spans: list[ClipSpan] = []
        raw_spans = item.get("spans")
        if isinstance(raw_spans, list) and raw_spans:
            for sp in raw_spans:
                if isinstance(sp, dict):
                    resolved_sp = _resolve_span_entry(sp, seg_by_id, transcript.segments)
                    if resolved_sp is not None:
                        spans.append(resolved_sp)
        if not spans:
            single_sp = _resolve_span_entry(item, seg_by_id, transcript.segments)
            if single_sp is not None:
                spans.append(single_sp)
        if not spans:
            continue

        spans = _merge_overlapping_spans(spans, seg_by_id, transcript.segments)
        if not spans:
            continue
        flat_seg_ids = _flatten_span_segment_ids(spans)
        first_seg_text = seg_by_id[flat_seg_ids[0]][1].text

        title = str(item.get("title") or "Highlight Clip").strip() or "Highlight Clip"
        hook = str(item.get("hook") or first_seg_text).strip() or title
        try:
            score = int(round(float(item.get("virality_score", 75))))
        except (TypeError, ValueError):
            score = 75
        score = max(0, min(100, score))

        raw_framing = str(item.get("suggested_framing") or "").strip()
        suggested_framing: FramingMode | None = (
            raw_framing if raw_framing in ("single_smart", "fit_blur") else None  # type: ignore[assignment]
        )

        raw_broll = item.get("broll_queries")
        broll = (
            [str(q).strip() for q in raw_broll if str(q).strip()]
            if isinstance(raw_broll, list)
            else []
        )
        reason = str(item.get("reason") or "").strip() or None
        social_caption = str(item.get("social_caption") or "").strip() or None
        raw_tags = item.get("hashtags")
        hashtags = (
            [str(t).strip() for t in raw_tags if str(t).strip()]
            if isinstance(raw_tags, list)
            else []
        )

        base_entry: dict[str, Any] = {
            "title": title,
            "hook": hook,
            "virality_score": score,
            "start": spans[0].start,
            "end": round(max(spans[0].start + 0.5, spans[-1].end), 3),
            "segment_ids": flat_seg_ids,
            "spans": spans,
            "suggested_framing": suggested_framing,
            "broll_queries": broll,
            "reason": reason,
            "social_caption": social_caption,
            "hashtags": hashtags,
        }
        raw_resolved.append(base_entry)

        was_trimmed_for_ceiling = (
            hard_ceiling is not None and total_spans_duration(spans) > hard_ceiling
        )
        norm_spans = _normalize_candidate_spans(
            spans, transcript.segments, seg_by_id,
            min_acceptable=min_acceptable, hard_ceiling=hard_ceiling,
        )
        if not norm_spans:
            continue

        norm_dur = total_spans_duration(norm_spans)
        if hard_ceiling is not None and norm_dur > hard_ceiling:
            continue

        norm_start = norm_spans[0].start
        norm_end = round(max(norm_start + 0.5, norm_spans[-1].end), 3)
        norm_entry = {
            **base_entry,
            "start": norm_start,
            "end": norm_end,
            "segment_ids": _flatten_span_segment_ids(norm_spans),
            "spans": norm_spans,
        }

        if norm_dur >= min_acceptable:
            normalized_items.append(norm_entry)
        elif not was_trimmed_for_ceiling:
            first_id = norm_spans[0].segment_ids[0]
            last_id = norm_spans[-1].segment_ids[-1]
            short_summaries.append(f"'{title}' ({first_id}..{last_id} = {norm_dur:.1f}s)")
            if norm_dur >= 5.0:
                short_fallback_items.append(norm_entry)

    if not raw_resolved:
        raise ValueError(
            "None of the LLM clip candidates referenced valid segment IDs from 02_transcript.json"
        )

    return (
        raw_resolved,
        normalized_items,
        short_fallback_items,
        short_summaries,
        seg_by_id,
        hard_ceiling,
    )


def _inspect_duration_compliance(
    raw_data: dict[str, Any],
    transcript: TranscriptArtifact,
    *,
    min_clip_sec: float | None,
    max_clip_sec: float | None,
) -> tuple[int, list[str]]:
    """Return `(strict_non_overlapping_count, short_candidate_summaries)` for repair checks."""
    _, normalized_items, _, short_summaries, _, _ = _classify_llm_candidates(
        raw_data,
        transcript,
        min_clip_sec=min_clip_sec,
        max_clip_sec=max_clip_sec,
    )
    sorted_strict = sorted(
        normalized_items, key=lambda c: c["virality_score"], reverse=True
    )
    accepted: list[dict[str, Any]] = []
    for entry in sorted_strict:
        if not _overlaps_existing(entry, accepted):
            accepted.append(entry)
    return len(accepted), short_summaries


def resolve_clips_from_llm_json(
    raw_data: dict[str, Any],
    transcript: TranscriptArtifact,
    *,
    provider: str,
    model: str,
    max_clips: int = 5,
    min_clip_sec: float | None = None,
    max_clip_sec: float | None = None,
    min_clips: int = 1,
    target_max_clips: int | None = None,
) -> ClipsPlanArtifact:
    """Lock LLM segment/span selections deterministically to `02_transcript.json` with duration & jump-cut guardrails."""
    (
        raw_resolved,
        normalized_items,
        short_fallback_items,
        _,
        seg_by_id,
        hard_ceiling,
    ) = _classify_llm_candidates(
        raw_data,
        transcript,
        min_clip_sec=min_clip_sec,
        max_clip_sec=max_clip_sec,
    )

    accepted_items: list[dict[str, Any]] = []
    if normalized_items:
        normalized_items.sort(key=lambda c: c["virality_score"], reverse=True)
        for entry in normalized_items:
            if _overlaps_existing(entry, accepted_items):
                continue
            accepted_items.append(entry)
            if len(accepted_items) >= max(1, max_clips):
                break

        min_target = min(max(1, min_clips), max(1, max_clips))
        if len(accepted_items) < min_target and short_fallback_items:
            short_sorted = sorted(
                short_fallback_items,
                key=lambda c: (c["virality_score"], total_spans_duration(c["spans"])),
                reverse=True,
            )
            for entry in short_sorted:
                if _overlaps_existing(entry, accepted_items):
                    continue
                accepted_items.append(entry)
                if len(accepted_items) >= min_target:
                    break
    elif short_fallback_items:
        short_sorted = sorted(
            short_fallback_items,
            key=lambda c: (c["virality_score"], total_spans_duration(c["spans"])),
            reverse=True,
        )
        fallback_cap = (
            min(max(1, max_clips), max(1, target_max_clips))
            if target_max_clips is not None
            else max(1, max_clips)
        )
        for entry in short_sorted:
            if _overlaps_existing(entry, accepted_items):
                continue
            accepted_items.append(entry)
            if len(accepted_items) >= fallback_cap:
                break
    else:
        # All-rejected safety net (no >= 5s within-ceiling picks, e.g. single segment > hard_ceiling):
        # clamp the highest-scored candidate cleanly to word boundaries inside hard_ceiling.
        best = max(raw_resolved, key=lambda c: c["virality_score"])
        first_sp = best["spans"][0]
        if hard_ceiling is not None and (first_sp.end - first_sp.start) > hard_ceiling:
            max_end = round(first_sp.start + hard_ceiling, 3)
            seg_obj = seg_by_id[first_sp.segment_ids[0]][1]
            word_ends = [
                w.end
                for w in (seg_obj.words or [])
                if first_sp.start + 0.5 <= w.end <= max_end
            ]
            clamped_end = round(max(word_ends), 3) if word_ends else max_end
            clamped_sp = ClipSpan(
                start=first_sp.start,
                end=max(round(first_sp.start + 0.5, 3), clamped_end),
                segment_ids=[first_sp.segment_ids[0]],
            )
        else:
            clamped_sp = first_sp
        accepted_items = [
            {
                **best,
                "start": clamped_sp.start,
                "end": clamped_sp.end,
                "segment_ids": list(clamped_sp.segment_ids),
                "spans": [clamped_sp],
            }
        ]

    if not accepted_items:
        accepted_items = [raw_resolved[0]]

    candidates = [
        ClipCandidate(
            clip_id=f"clip_{idx:02d}",
            title=entry["title"],
            hook=entry["hook"],
            virality_score=entry["virality_score"],
            start=entry["start"],
            end=entry["end"],
            segment_ids=entry["segment_ids"],
            spans=entry["spans"],
            suggested_framing=entry["suggested_framing"],
            broll_queries=entry["broll_queries"],
            reason=entry["reason"],
            social_caption=entry["social_caption"],
            hashtags=entry["hashtags"],
        )
        for idx, entry in enumerate(accepted_items, start=1)
    ]
    return ClipsPlanArtifact(
        provider=provider,
        model=model,
        target_max_clips=target_max_clips,
        clips=candidates,
    )


class LiveCuratorAdapter(BlockAdapter):
    """Live Block 3 provider-neutral editorial curator via `ResilientLLMRouter`."""

    block_name = "curator"
    adapter_name = "multi_llm_curator"
    description = (
        "Live provider-neutral LLM curator via ResilientLLMRouter: multi-provider fallback chain, "
        "metadata/caption enrichment, Single-Call Structured Time-Window Prompting, & jump-cut spans"
    )
    mode = "live"
    required_artifacts = ("02_transcript.json",)
    output_artifact = "03_clips_plan.json"

    def __init__(
        self,
        *,
        settings_provider: Callable[[], Settings] = get_settings,
        http_client_factory: Callable[[float], httpx.Client] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        llm_router: ResilientLLMRouter | None = None,
    ) -> None:
        self.settings_provider = settings_provider
        self.http_client_factory = http_client_factory or (
            lambda timeout: httpx.Client(timeout=timeout, follow_redirects=True)
        )
        self.sleep_fn = sleep_fn
        self.llm_router = llm_router or ResilientLLMRouter(
            http_client_factory=self.http_client_factory,
            sleep_fn=self.sleep_fn,
        )

    def run(self, ctx: BlockContext) -> ClipsPlanArtifact:
        transcript = ctx.workspace.read_json_artifact(
            "02_transcript.json", TranscriptArtifact
        )
        meta: MetaArtifact | None = None
        if ctx.workspace.has_artifact("01_meta.json"):
            meta = ctx.workspace.read_json_artifact("01_meta.json", MetaArtifact)

        captions: CoarseCaptionArtifact | None = None
        if ctx.workspace.has_artifact("01_captions.json"):
            try:
                captions = ctx.workspace.read_json_artifact(
                    "01_captions.json", CoarseCaptionArtifact
                )
            except Exception:
                captions = None

        jcfg = ctx.job_config
        eff_min_sec = ctx.min_clip_sec or jcfg.min_clip_sec
        eff_max_sec = ctx.max_clip_sec or jcfg.max_clip_sec

        # Auto-compute proportional min_clips..max_clips from source duration when not explicitly overridden
        explicit_range = bool(jcfg.explicit_clip_range)
        if not explicit_range and meta is not None and meta.duration_sec > 0:
            eff_min_clips, eff_max_clips = default_dynamic_clip_range(
                meta.duration_sec, eff_min_sec, eff_max_sec
            )
        else:
            eff_min_clips = jcfg.min_clips
            eff_max_clips = jcfg.max_clips

        artifact = self.curate_transcript(
            transcript,
            meta=meta,
            captions=captions,
            min_clip_sec=eff_min_sec,
            max_clip_sec=eff_max_sec,
            min_clips=eff_min_clips,
            max_clips=eff_max_clips,
            angle_preset=jcfg.angle_preset,
            custom_brief=jcfg.custom_brief,
        )
        artifact.billing_key = ctx.billing_keys.get("")
        ctx.workspace.write_json_artifact(self.output_artifact, artifact)
        return artifact

    def curate_transcript(
        self,
        transcript: TranscriptArtifact,
        *,
        meta: MetaArtifact | None = None,
        captions: CoarseCaptionArtifact | None = None,
        min_clip_sec: float | None = None,
        max_clip_sec: float | None = None,
        min_clips: int = 1,
        max_clips: int | None = None,
        angle_preset: str | None = None,
        custom_brief: str | None = None,
    ) -> ClipsPlanArtifact:
        cfg = self.settings_provider()

        eff_min = min_clip_sec if min_clip_sec is not None else cfg.curator_min_clip_sec
        eff_max = max_clip_sec if max_clip_sec is not None else cfg.curator_max_clip_sec
        if meta is not None and meta.duration_sec > 0 and meta.duration_sec < eff_min:
            eff_min = round(max(5.0, meta.duration_sec * 0.7), 1)
            eff_max = round(max(eff_min + 1.0, meta.duration_sec), 1)
        eff_max_clips = max_clips if max_clips is not None else cfg.curator_max_clips
        eff_min_clips = max(1, min(min_clips, eff_max_clips))
        reserve_target_clips = min(100, eff_max_clips + RESERVE_POOL_EXTRA_CLIPS)
        eff_angle = angle_preset if angle_preset else cfg.curator_angle_preset
        eff_brief = (
            custom_brief
            if custom_brief is not None and custom_brief != ""
            else cfg.curator_custom_brief
        )

        system_prompt = build_system_prompt(
            transcript_language=transcript.language,
            output_language=cfg.curator_output_language,
            angle_preset=eff_angle,
            custom_brief=eff_brief,
            min_clip_sec=eff_min,
            max_clip_sec=eff_max,
            min_clips=eff_min_clips,
            max_clips=eff_max_clips,
            reserve_target_clips=reserve_target_clips,
            transcript_provider=transcript.provider,
        )

        return self._curate_with_llm(
            system_prompt=system_prompt,
            transcript=transcript,
            meta=meta,
            captions=captions,
            cfg=cfg,
            min_clip_sec=eff_min,
            max_clip_sec=eff_max,
            min_clips=eff_min_clips,
            max_clips=eff_max_clips,
            reserve_target_clips=reserve_target_clips,
        )

    def _curate_with_llm(
        self,
        *,
        system_prompt: str,
        transcript: TranscriptArtifact,
        meta: MetaArtifact | None,
        captions: CoarseCaptionArtifact | None,
        cfg: Settings,
        min_clip_sec: float,
        max_clip_sec: float,
        min_clips: int,
        max_clips: int,
        reserve_target_clips: int | None = None,
    ) -> ClipsPlanArtifact:
        eff_request_max = max(max_clips, int(reserve_target_clips or max_clips))
        meta_context = format_metadata_context(meta, captions)
        pacing_hint = compute_segment_density_hint(transcript, min_clip_sec, max_clip_sec)
        pacing_line = f"{pacing_hint}\n" if pacing_hint else ""
        full_transcript_text = format_compact_transcript(
            transcript,
            max_chars=cfg.curator_max_prompt_chars * 10,
            meta=meta,
        )
        sticky_target: LLMTarget | None = None

        # Single-Call Structured Time-Window Prompting
        context_prefix = f"{meta_context}\n\n" if meta_context else ""
        reserve_note = (
            f" plus up to {eff_request_max - max_clips} ranked backup(s) (up to {eff_request_max} total)"
            if eff_request_max > max_clips
            else ""
        )
        user_prompt = (
            f"{context_prefix}"
            f"Curate between {min_clips} and {max_clips} primary highlight clips{reserve_note} "
            f"(target ~{min_clip_sec:.0f}-{max_clip_sec:.0f}s each, prioritizing complete 1-span story arcs) "
            f"from the transcript below.\n{pacing_line}\n=== TRANSCRIPT ===\n{full_transcript_text}"
        )
        if len(user_prompt) <= cfg.curator_max_prompt_chars:
            resp = self.llm_router.generate_json(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                cfg=cfg,
                preferred_target=sticky_target,
            )
            sticky_target = LLMTarget(provider=resp.provider, model=resp.model)
            strict_count, short_summaries = _inspect_duration_compliance(
                resp.data,
                transcript,
                min_clip_sec=min_clip_sec,
                max_clip_sec=max_clip_sec,
            )
            initial_plan = resolve_clips_from_llm_json(
                resp.data,
                transcript,
                provider=resp.provider,
                model=resp.model,
                max_clips=eff_request_max,
                min_clip_sec=min_clip_sec,
                max_clip_sec=max_clip_sec,
                min_clips=min_clips,
                target_max_clips=max_clips,
            )
            min_acceptable = max(5.0, float(min_clip_sec) * 0.8)
            transcript_span = (
                max(0.0, transcript.segments[-1].end - transcript.segments[0].start)
                if transcript.segments
                else 0.0
            )
            if (
                strict_count < min_clips
                and transcript_span >= min_acceptable
                and (short_summaries or strict_count == 0)
            ):
                hard_ceiling = compute_hard_ceiling_sec(max_clip_sec)
                rejected_note = (
                    "; ".join(short_summaries[:6])
                    or "Selected clips fell outside target duration."
                )
                repair_prompt = (
                    f"{user_prompt}\n\n"
                    "DURATION CORRECTION REQUIRED:\n"
                    f"Your previous selection produced only {strict_count} clip(s) meeting the "
                    f"{min_acceptable:.0f}s minimum acceptable duration (target {min_clip_sec:.0f}–{max_clip_sec:.0f}s, "
                    f"hard ceiling {hard_ceiling:.0f}s). Rejected short picks: {rejected_note}.\n"
                    f"Please re-select between {min_clips} and {max_clips} distinct non-overlapping clips "
                    f"(plus any ranked backups), expanding each span across enough consecutive segments so "
                    f"(end_sec - start_sec) falls inside {min_clip_sec:.0f}–{max_clip_sec:.0f}s while keeping stories complete."
                )
                try:
                    repair_resp = self.llm_router.generate_json(
                        system_prompt=system_prompt,
                        user_prompt=repair_prompt,
                        cfg=cfg,
                        preferred_target=sticky_target,
                    )
                    repair_strict, _ = _inspect_duration_compliance(
                        repair_resp.data,
                        transcript,
                        min_clip_sec=min_clip_sec,
                        max_clip_sec=max_clip_sec,
                    )
                    repair_plan = resolve_clips_from_llm_json(
                        repair_resp.data,
                        transcript,
                        provider=repair_resp.provider,
                        model=repair_resp.model,
                        max_clips=eff_request_max,
                        min_clip_sec=min_clip_sec,
                        max_clip_sec=max_clip_sec,
                        min_clips=min_clips,
                        target_max_clips=max_clips,
                    )
                    if (repair_strict, len(repair_plan.clips)) > (
                        strict_count,
                        len(initial_plan.clips),
                    ):
                        return repair_plan
                except Exception:
                    pass
            return initial_plan

        if not transcript.segments:
            raise ValueError("Cannot curate an empty transcript within the prompt budget")
        chunk_instruction = (
            "Curate up to {count} highlight clips "
            f"(target ~{min_clip_sec:.0f}-{max_clip_sec:.0f}s each). "
            "Select highlights from the primary chunk and use neighbor context to include the full story "
            f"when a highlight crosses a chunk boundary.\n{pacing_line}\n"
        )
        max_chars = cfg.curator_max_prompt_chars
        instruction_cost = len(chunk_instruction.format(count=max(2, eff_request_max)))
        if instruction_cost >= max_chars:
            chunk_instruction = ""
            instruction_cost = 0
        # Leave room for transcript rows when source metadata or captions are large.
        metadata_budget = max(0, max_chars - instruction_cost - 1000)
        context_prefix = (
            f"{meta_context[:metadata_budget - 2].rstrip()}\n\n"
            if meta_context and metadata_budget > 2 else ""
        )
        chunk_budget = max_chars - instruction_cost - len(context_prefix)
        chunks = build_overlapping_transcript_chunks(
            transcript.segments,
            max_chunk_chars=chunk_budget,
            overlap_sec=min(max_clip_sec, 60.0),
            overlap_max_chars=chunk_budget // 10,
        )

        merged_raw_clips: list[dict[str, Any]] = []
        used_provider = "llm"
        used_model = "unknown"
        per_chunk_max = max(2, math.ceil(eff_request_max / len(chunks)))
        for chunk_text in chunks:
            user_prompt = f"{context_prefix}{chunk_instruction.format(count=per_chunk_max)}{chunk_text}"
            chunk_resp = self.llm_router.generate_json(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                cfg=cfg,
                preferred_target=sticky_target,
            )
            sticky_target = LLMTarget(provider=chunk_resp.provider, model=chunk_resp.model)
            used_provider = chunk_resp.provider
            used_model = chunk_resp.model
            if isinstance(chunk_resp.data.get("clips"), list):
                merged_raw_clips.extend(chunk_resp.data["clips"])

        return resolve_clips_from_llm_json(
            {"clips": merged_raw_clips},
            transcript,
            provider=used_provider,
            model=used_model,
            max_clips=eff_request_max,
            min_clip_sec=min_clip_sec,
            max_clip_sec=max_clip_sec,
            min_clips=min_clips,
            target_max_clips=max_clips,
        )
