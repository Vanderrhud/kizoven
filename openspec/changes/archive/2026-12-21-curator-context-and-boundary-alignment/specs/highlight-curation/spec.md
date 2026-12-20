# Spec Delta

## ADDED Requirements

### Requirement: Neighboring Overlap Context Across Chunked Long Transcripts

When a transcript exceeds Block 3's single-call prompt character budget and falls back to multi-chunk curation, each chunk prompt MUST include bounded neighboring overlap segments from the adjacent previous and next chunks (marked distinctly around the primary chunk window) so highlights crossing a chunk seam remain visible and selectable, with overlapping picks deduplicated during final resolution.

#### Scenario: Chunked transcript prompt includes bounded leading and trailing neighbor context

- **WHEN** a transcript exceeds `curator_max_prompt_chars` and splits into multiple chunks
- **THEN** chunk `2` includes trailing segments from chunk `1` as leading context and leading segments from chunk `3` (when present) as trailing context without exceeding the prompt character budget

#### Scenario: Highlight straddling a chunk boundary is curated completely without duplicate output

- **WHEN** a compelling highlight spans segments across the boundary between chunk `1` and chunk `2` and both chunk responses reference overlapping segments of that highlight
- **THEN** final clip resolution produces one complete non-overlapping clip spanning the full highlight rather than cutting it at the chunk seam or emitting duplicate clips

### Requirement: Deterministic Sentence and Speech-Pause Boundary Alignment for Mixed ID and EN Speech

When resolving candidate clip spans, Block 3 MUST tighten incomplete start and end segment boundaries toward nearby sentence-ending punctuation (`.`, `!`, `?`, `…`), speaker turns, or natural speech pause gaps while supporting sparse-punctuation mixed Indonesian and English clauses, strictly respecting `hard_ceiling` and never shrinking a compliant clip below the acceptable duration floor.

#### Scenario: Clip ending mid-sentence extends to finish the sentence within hard ceiling

- **WHEN** a candidate clip ends on a segment without terminal punctuation and the gap to the immediately following segment is smaller than the pause threshold while extending by 1–2 segments stays within `hard_ceiling`
- **THEN** boundary alignment extends the clip end to the closing sentence or natural speech pause instead of cutting off mid-thought

#### Scenario: Clip starting on a mid-clause Indonesian or English connector aligns cleanly

- **WHEN** a candidate clip begins immediately after an unfinished prior segment (tiny gap and no terminal punctuation) or on a continuation connector such as `karena`, `tapi`, `jadi`, `and`, `but`, or `so`
- **THEN** boundary alignment snaps the clip start to a clean nearby sentence, speaker-turn, or pause boundary while preserving duration compliance

#### Scenario: Clean boundaries and strict duration ceilings are preserved

- **WHEN** a candidate clip already starts and ends on clean sentence or pause boundaries, or extending would exceed `hard_ceiling`
- **THEN** boundary alignment leaves the clean boundary untouched and trims oversized spans preferentially at sentence or pause boundaries within `hard_ceiling`

### Requirement: Mixed Indonesian and English Curation Prompt Guidance

Block 3's system curation prompt MUST include concise guidance for code-switched Indonesian and English speech, instructing the language model to start on clean hooks or speaker turns, close complete thoughts/sentences even when STT punctuation is sparse, and keep natural mixed-language phrasing in titles and hooks without forcing translation.

#### Scenario: System prompt includes mixed Indonesian and English boundary guidance

- **WHEN** Block 3 constructs its system editorial prompt
- **THEN** the prompt directs the model to handle mixed Indonesian and English speech naturally, avoid mid-clause cuts when punctuation is sparse, and preserve natural mixed-language phrasing
