# Proposal

## Why

When long transcripts exceed Block 3's single-call prompt budget, `curator.py` currently splits segments into hard, non-overlapping chunks with zero neighboring context, causing strong highlights straddling a chunk boundary to be cut in half or missed. In addition, candidate clip start and end boundaries are accepted verbatim from raw LLM segment indices even when they cut mid-sentence or mid-clause in sparse-punctuation mixed Indonesian and English speech.

## What Changes

- Add neighboring overlap context across fallback transcript chunks in `kizoven-api/app/blocks/curator.py` so each chunk includes bounded leading and trailing neighbor segments (clearly delineated in the chunk prompt while allowing boundary-straddling highlights to be selected cleanly and deduplicated during global resolution).
- Add deterministic sentence and speech-pause boundary alignment in `kizoven-api/app/blocks/curator.py` when resolving candidate spans:
  - Prefer snapping incomplete clip starts and ends onto natural sentence-ending punctuation (`.`, `!`, `?`, `…`), speaker turns, or speech pause gaps (`>= 0.45s`), handling continuation connectors and sparse punctuation common in mixed Indonesian and English speech.
  - Preserve strict duration guardrails: never exceed `hard_ceiling`, never shrink an already compliant clip below `min_acceptable`, and leave clean boundaries untouched.
- Enrich `build_system_prompt` in `kizoven-api/app/blocks/curator.py` with concise mixed Indonesian + English editorial guidance (clean hooks, natural pause/sentence closure, preserving natural mixed-language phrasing without forcing translation).

## Capabilities

### New Capabilities

- None.

### Modified Capabilities

- `highlight-curation`: Add neighboring chunk overlap context for long chunked transcripts and deterministic sentence/pause boundary alignment plus mixed Indonesian + English boundary guidance.

## Impact

- Affected backend modules in `kizoven-api/`:
  - `app/blocks/curator.py` (neighboring chunk overlap builder, deterministic sentence/pause boundary aligner, mixed ID+EN prompt guidance)
  - `tests/test_curator.py` (unit tests for overlapping chunk context, seam-crossing highlight curation, mixed ID+EN start/end boundary snapping, duration ceiling/floor preservation, and existing regression safety)
- No database migrations, no API schema changes, no new dependencies, and no unapproved product limits (`D-013`).
