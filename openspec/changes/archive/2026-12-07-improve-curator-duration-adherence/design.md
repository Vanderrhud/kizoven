# Design

## Context

See `proposal.md` for motivation and `specs/highlight-curation/spec.md` for behavioral requirements. During live verification on a 6.6-minute fast-paced interview (~1.6s average segment duration), `LiveCuratorAdapter` received 4 valid non-overlapping candidates of `12–16s` for `min_clips=2, max_clips=3, min_clip_sec=30, max_clip_sec=75`. Because `min_acceptable = 24.0s`, all 4 were rejected and the single-clip safety net emitted only `clip_01` (`15.68s`).

## Goals / Non-Goals

**Goals:**
- Help any LLM (`D-007` provider-neutral) hit the user's chosen duration bucket (`Short`, `Balanced`, `Deep`, or custom API bounds) cleanly without modifying downstream blocks.
- Keep editorial story boundaries intact by letting the LLM adjust segment spans in a bounded 1× repair call rather than blindly extending segments deterministically in code.
- Ensure fallback resolution never drops down to 1 clip when multiple valid `>= 5s` story arcs exist.

**Non-Goals:**
- Refactoring Gemini HTTP client calls into multi-provider transport abstractions (explicitly deferred to Inbox Item #3).
- Adding multi-turn conversational loops (> 1 repair retry) that inflate latency or token cost.

## Decisions

### 1. Deterministic Segment Pacing Hint (`compute_segment_density_hint`)
Compute `avg_step = total_span / len(transcript.segments)` directly from `02_transcript.json` and estimate `round(min_clip_sec / avg_step)..round(max_clip_sec / avg_step)` consecutive segments in `user_prompt`. Update `build_system_prompt` Rule #2 with explicit timestamp subtraction (`end_sec - start_sec`), floor/ceiling numbers, and change the JSON schema example span from `S001..S003` to `S001..S018`.

### 2. Bounded Single-Shot Repair Retry in `_call_gemini` (Single-Call Path)
Introduce pure helper `_inspect_duration_compliance` using the same span resolution, hard-ceiling normalization, and anti-overlap rules as `resolve_clips_from_llm_json` to count `strict_count` and collect rejected short candidate summaries (`title`, segment range, duration in seconds). If `strict_count < min_clips` and total transcript span `>= min_acceptable`, execute at most 1 repair call with a `DURATION CORRECTION REQUIRED:` addendum. Compare `(strict_count, len(clips))` between initial and repaired plans and adopt repaired only if strictly improved; catch all repair exceptions and fall back cleanly to `initial_plan`.

### 3. Multi-Clip Graceful Short-Clip Fallback & Mixed Top-Up in `resolve_clips_from_llm_json`
Add `min_clips: int = 1` (default `1` for backwards compatibility). Track `short_fallback_items` separately for candidates with `5.0 <= norm_dur < min_acceptable` that were NOT truncated from above `hard_ceiling`.
- If `normalized_items` has `< min(min_clips, max_clips)` non-overlapping accepted items, top up cleanly from `short_fallback_items` sorted by `(virality_score, duration)` descending.
- If `normalized_items` is empty and `short_fallback_items` is non-empty, accept non-overlapping short clips up to `target_max_clips` (or `max_clips`).
- Keep the existing single-best word-boundary clamp fallback only when both `normalized_items` and `short_fallback_items` are empty.

## Risks / Trade-offs

- [1× repair retry doubles LLM latency on fast-paced or weaker models when first call misses duration] → Bounded strictly to 1 attempt, skipped completely when `strict_count >= min_clips`, and never fails a job if the repair call errors out.
- [Prompt phrasing & fallback still tested against existing unit tests] → Keep `min_clips=1` default on `resolve_clips_from_llm_json` and preserve strict exclusion of `< 5s` micro-clips and ceiling-trimmed stubs so all existing `test_curator.py` tests remain intact.
