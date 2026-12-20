# Tasks

## 1. Neighboring Overlap Context for Chunked Long Transcripts

- [x] 1.1 Implement `build_overlapping_transcript_chunks` and integrate clearly labeled leading/trailing neighbor context into the multi-chunk fallback path in `kizoven-api/app/blocks/curator.py` (strictly preserving `curator_max_prompt_chars` and forward progress on small budgets), and verify chunk overlap formatting and boundary-straddling highlight deduplication in `kizoven-api/tests/test_curator.py`.

## 2. Deterministic Sentence & Pause Boundary Alignment + Mixed ID/EN Prompt Guidance

- [x] 2.1 Implement deterministic `align_span_boundaries` in `kizoven-api/app/blocks/curator.py` to snap incomplete clip start/end boundaries to nearby sentence-ending punctuation, speaker changes, or speech pause gaps for mixed Indonesian and English speech without violating `hard_ceiling`, `min_acceptable`, or clean boundaries, and add concise mixed Indonesian + English editorial guidance to `build_system_prompt`; verify all start/end alignment, ceiling-trim, clean-boundary preservation, and mixed ID/EN cases in `kizoven-api/tests/test_curator.py`.

## 3. Verification

- [x] 3.1 Run `cd kizoven-api && env -u PROBE_TIMEOUT_SEC STORAGE_BACKEND=local COMPUTE_BACKEND=local .venv/bin/python -m pytest -q --tb=short tests/test_curator.py` and `openspec validate --all --strict`, and confirm zero failures.
- [x] 3.2 Run the full `kizoven-api` pytest suite (`env -u PROBE_TIMEOUT_SEC DATABASE_URL="postgresql://autoclipper:autoclipper@127.0.0.1:5432/autoclipper_test" STORAGE_BACKEND=local COMPUTE_BACKEND=local .venv/bin/python -m pytest -q --tb=short`) and confirm zero failures.

## Workflow follow-up

- Review `git diff` and verify against OpenSpec requirements before archiving `curator-context-and-boundary-alignment`.
- Archive the change, commit locally, and update `Kokpit Kizoven`.
