# Design

## Context

See `proposal.md` for motivation and scope. `kizoven-api/app/blocks/curator.py` already handles single-call structured time-window prompting for transcripts under `curator_max_prompt_chars`, duration-proportional clip scaling (`explicit_clip_range`), and bounded duration repair retries. Two editorial quality gaps remain for Wave B2 (`#10`):

1. Fallback multi-chunk splitting (`_curate_with_llm`) builds disjoint segment slices with zero overlap, severing highlights that cross chunk boundaries.
2. Candidate resolution (`_normalize_candidate_spans` / `resolve_clips_from_llm_json`) uses raw LLM segment start/end indices even when they begin or end mid-clause in casual mixed Indonesian + English speech where Deepgram punctuation can be sparse.

## Goals / Non-Goals

**Goals:**
- Provide bounded neighboring overlap context between consecutive fallback transcript chunks so seam-crossing highlights are curated intact and deduplicated cleanly.
- Deterministically snap incomplete start/end span boundaries to nearby sentence-ending punctuation, speaker changes, or natural speech pause gaps (`>= 0.45s`) for mixed Indonesian + English speech without violating `hard_ceiling` or `min_acceptable`.
- Keep all behavior deterministic, fast, pure-Python (zero extra LLM calls or dependencies), and 100% compatible with existing `curator.py` tests and contracts.

**Non-Goals:**
- Adding extra LLM post-processing calls or changing the LLM provider router (`D-007`).
- Modifying database schemas, API routes, or `03_clips_plan.json` artifact schema.
- Introducing any clip-count caps or duration policy restrictions (`D-013`).

## Decisions

### 1. Bounded Neighboring Overlap Helper (`build_overlapping_transcript_chunks`)
- **Decision:** Extract a pure helper `build_overlapping_transcript_chunks(segments, *, max_chunk_chars, overlap_sec, overlap_max_chars)` used by `_curate_with_llm` fallback chunking.
  - Primary chunks are built within a primary char budget (reserving space for leading + trailing neighbor context so the full prompt never exceeds `curator_max_prompt_chars`).
  - For chunk `i`, collect up to `overlap_sec` (default `min(max_clip_sec, 60.0)`) and at most `overlap_max_chars` of trailing segments from chunk `i - 1` as `leading_context` and leading segments from chunk `i + 1` as `trailing_context`.
  - Format each chunk prompt with clear markers (`=== LEADING NEIGHBOR CONTEXT (optional for boundary-crossing highlights) ===`, `=== PRIMARY CHUNK i/N ===`, `=== TRAILING NEIGHBOR CONTEXT (optional for boundary-crossing highlights) ===`).
  - Because `resolve_clips_from_llm_json` resolves segment IDs against the full `transcript` and applies `ANTI_OVERLAP_RATIO_THRESHOLD` (`0.25`) ranked by `virality_score`, seam-crossing clips selected from either neighboring chunk resolve cleanly and never duplicate.
- **Rationale:** Purely deterministic, preserves prompt budget strictly, requires zero extra LLM calls, and lets existing overlap deduplication handle cross-chunk duplicates naturally.

### 2. Deterministic Sentence & Pause Boundary Alignment (`align_span_boundaries`)
- **Decision:** Add a focused helper `align_span_boundaries(spans, transcript_segments, seg_by_id, *, min_acceptable, hard_ceiling)` called inside candidate resolution after resolving raw segment IDs (and before/alongside `hard_ceiling` trimming):
  - Constants:
    - `NATURAL_PAUSE_GAP_SEC = 0.45` (clean breath/sentence pause between consecutive segments)
    - `TIGHT_CONTINUATION_GAP_SEC = 0.35` (tight mid-clause continuation)
    - `SENTENCE_END_PUNCT = (".", "!", "?", "…")`
    - `CONTINUATION_STARTERS`: lowercase Indonesian + English mid-clause starters (`"karena"`, `"tapi"`, `"tetapi"`, `"jadi"`, `"terus"`, `"lalu"`, `"dan"`, `"atau"`, `"yang"`, `"padahal"`, `"makanya"`, `"soalnya"`, `"biar"`, `"supaya"`, `"kalau"`, `"and"`, `"but"`, `"so"`, `"because"`, `"or"`, `"which"`, `"that"`, `"then"`, `"however"`).
    - `CONTINUATION_ENDERS`: trailing dangling connectors (`","`, `";"`, `":"`, `"—"`, `"-"`, or ending word in `CONTINUATION_STARTERS` / `"di"`, `"ke"`, `"dari"`, `"untuk"`, `"to"`, `"of"`, `"in"`, `"for"`, `"with"`).
  - **End alignment (lookahead up to 2 segments, then backtrack trim if over ceiling):**
    - If a span's last segment does NOT end with `SENTENCE_END_PUNCT` AND (gap to next segment `< NATURAL_PAUSE_GAP_SEC` with same speaker, OR last segment ends with a continuation ender):
      - Look ahead 1–2 segments (only while total clip duration stays `<= hard_ceiling` and does not cross into an unrelated long pause unless completing the clause) and stop at the first segment that ends with `SENTENCE_END_PUNCT`, precedes a pause `>= NATURAL_PAUSE_GAP_SEC`, or precedes a speaker change.
    - When trimming a span that exceeds `hard_ceiling`, prefer stopping at the latest segment inside `hard_ceiling` that ends cleanly (punctuation, pause `>= NATURAL_PAUSE_GAP_SEC`, or speaker turn) if one exists without dropping below `min_acceptable`.
  - **Start alignment (at most 1 segment step):**
    - If a span's first segment starts mid-clause (previous segment exists with gap `< TIGHT_CONTINUATION_GAP_SEC`, same speaker, and previous segment does NOT end with `SENTENCE_END_PUNCT` — OR first segment starts with a `CONTINUATION_STARTERS` token and has tight gap `< NATURAL_PAUSE_GAP_SEC` from the prior segment):
      - Prefer stepping **forward** 1 segment if the next segment starts cleanly (after terminal punctuation / pause / speaker turn) AND remaining clip duration stays `>= min_acceptable`;
      - Otherwise, step **backward** 1 segment if the previous segment begins cleanly AND total clip duration stays `<= hard_ceiling`.
  - Clean boundaries (already preceded/followed by punctuation, pause `>= NATURAL_PAUSE_GAP_SEC`, or speaker turn) are left completely untouched!
- **Rationale:** Zero ML overhead, deterministic and easy to test on Indonesian + English transcripts, strictly bounded so it never violates duration floors/ceilings or breaks existing clean LLM picks.

### 3. Mixed ID + EN Guidance in `build_system_prompt`
- **Decision:** Add one concise editorial bullet in `build_system_prompt` covering mixed Indonesian + English speech: start on a clean hook/pause/speaker turn, close complete clauses even when STT punctuation is light, and preserve natural mixed-language phrasing in `title`/`hook` without forcing unnatural translation.

## Risks / Trade-offs

- **Over-eager snapping on existing unit tests:** If boundary alignment mutates segments that existing unit tests expect verbatim, tests could fail. → *Mitigation:* Only snap when a boundary is demonstrably incomplete (missing terminal punctuation + tight gap or continuation connector); clean boundaries (including standard stub/synthetic segments ending in `.` or separated by pauses) remain 100% untouched.
- **Tiny `curator_max_prompt_chars` in unit tests:** Very small prompt budgets in tests (e.g., 2000–3000 chars) must still make forward progress and never infinite-loop when reserving overlap space. → *Mitigation:* Cap overlap char budget strictly to `<= 20%` of `chunk_budget` and always advance the primary chunk by at least 1 segment per chunk.
