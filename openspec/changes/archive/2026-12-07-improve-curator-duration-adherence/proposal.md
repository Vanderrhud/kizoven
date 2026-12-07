# Proposal

## Why

On fast-paced dialogue videos, Block 3 (`curator`) currently tends to select short spans (`12–16s`) even when the user requests longer ranges (`30–75s`), because LLMs estimate clip length by line count instead of subtracting transcript timestamps and the prompt example shows only a 3-segment span (`S001..S003`). Worse, when every candidate falls below `0.8 * min_clip_sec`, `resolve_clips_from_llm_json` drops all candidates and keeps only one `[best]` clip instead of preserving multiple valid story arcs.

## What Changes

- **Layer 1 (Prompt & Pacing Hint)**: Add deterministic transcript segment pacing hints (`compute_segment_density_hint`) and strengthen duration timestamp arithmetic guidance in `build_system_prompt`, updating the example span beyond `S001..S003`.
- **Layer 2 (Bounded Duration Repair Retry)**: Inspect initial candidates for duration compliance against user `min_clip_sec..max_clip_sec` and run at most one bounded repair prompt with concrete rejected durations if compliant clips fall below `min_clips`, degrading gracefully to the initial plan on repair errors.
- **Layer 3 (Multi-Clip Graceful Short-Clip Fallback)**: Preserve non-overlapping `>= 5.0s` short candidates up to `target_max_clips` when all candidates are short, and top up mixed results to `min_clips`, while keeping `< 5.0s` micro-clips and ceiling-truncated stubs rejected and preserving the single-segment hard-ceiling word-boundary clamp fallback.
- Out of scope: refactoring Block 3 LLM transport/provider fallback chains (handled separately as provider-agnostic LLM resilience per `D-007`).

## Capabilities

### New Capabilities

- `highlight-curation`: Provider-agnostic Block 3 editorial clip curation with deterministic pacing hints, bounded single-shot duration repair retry, and multi-clip graceful short-clip fallback.

### Modified Capabilities

## Impact

- `kizoven-api/app/blocks/curator.py`: pacing hint generation, prompt wording/example update, duration compliance inspection, bounded repair retry, and `resolve_clips_from_llm_json` multi-clip short fallback + `min_clips` top-up.
- `kizoven-api/tests/test_curator.py`: unit tests covering pacing hints, prompt rules, all-short multi-clip preservation, mixed top-up, single repair retry, and repair-error fallback.
- `docs/temporary/INBOX.md`: remove the resolved Block 3 duration adherence & short-clip fallback finding.
