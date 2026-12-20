# draft-clip-revisions Specification

## Purpose

Persists per-clip Quick-Fix editorial overrides for both unrendered draft clips and rendered clips with optimistic concurrency control and unified editor-to-renderer word boundary matching.

## Requirements

### Requirement: Persistent Draft Clip Override Storage

`PATCH /api/jobs/{job_id}/clips/{clip_id}` MUST persist validated `ClipOverrides` in `job_clips` even when the target clip exists only in `03_clips_plan.json` and has not yet been rendered, and subsequent editor reads and render executions MUST honor those persisted overrides without imposing an artificial per-edge trim nudge limit.

#### Scenario: Patching an unrendered draft clip persists overrides across reads

- **WHEN** a job has curated clips in `03_clips_plan.json` without an existing rendered `job_clips` row and the owner submits `PATCH /api/jobs/{job_id}/clips/{clip_id}` with valid overrides (such as subtitle preset, framing mode, trim bounds, or word edits)
- **THEN** the API persists a draft row in `job_clips` containing the merged `overrides` and returns them, and a subsequent `GET /api/jobs/{job_id}/clips/{clip_id}/editor` reflects those saved overrides

#### Scenario: Draft trim overrides obey clip span and source duration bounds without a fixed nudge cap

- **WHEN** the owner trims a draft clip outer edge by more than three seconds while staying within valid clip span and source duration bounds
- **THEN** the API accepts and persists the trim override without rejecting it on a fixed per-edge delta cap

#### Scenario: Rendering a draft clip applies persisted draft overrides

- **WHEN** a job proceeds to clip fetching and rendering after draft overrides were saved in `job_clips`
- **THEN** downstream rendering applies the saved `overrides` and preserves them in `job_clips`

### Requirement: Optimistic Concurrency via Revision Token

The clip editor read endpoint and clip override patch endpoint MUST expose a clip revision identifier (`head_revision_id`), and `PATCH /api/jobs/{job_id}/clips/{clip_id}` MUST reject requests whose supplied `expected_head_revision_id` does not match the current persisted revision with `HTTP 409 Conflict`.

#### Scenario: Patch with current revision token succeeds and advances revision

- **WHEN** the owner submits `PATCH /api/jobs/{job_id}/clips/{clip_id}` with `expected_head_revision_id` equal to the clip's current persisted revision identifier
- **THEN** the API commits the merged overrides, advances `head_revision_id`, and returns `HTTP 200` with the new revision identifier

#### Scenario: Patch with stale revision token returns HTTP 409 Conflict

- **WHEN** two tabs load the same clip revision, the first tab commits a `PATCH` that advances `head_revision_id`, and the second tab submits a `PATCH` carrying the older `expected_head_revision_id`
- **THEN** the API rejects the stale write with `HTTP 409 Conflict` and leaves the newer committed overrides untouched

### Requirement: Unified Editor and Renderer Word Boundary Intersection

The clip editor endpoint and Block 6 subtitle renderer MUST use the same word-span boundary intersection rule when projecting global transcript words onto effective clip spans, including words that partially cross a span edge rather than dropping them in one layer and burning them in the other.

#### Scenario: Boundary-crossing transcript word matches between editor and renderer

- **WHEN** a transcript word starts slightly before a clip span start or ends slightly after a clip span end while intersecting the effective span
- **THEN** `GET /api/jobs/{job_id}/clips/{clip_id}/editor` includes that word with the same projected clip timing rule used when Block 6 generates burned subtitles, and word edits targeting that word apply consistently during render

### Requirement: Lightweight Subtitle Style Overrides in ClipOverrides

`ClipOverrides` MUST support an optional `subtitle_style` object containing lightweight styling parameters (`vertical_position_pct`, `text_color`, `highlight_color`, `font_size_scale`, `uppercase`, `words_per_caption`), persisted through `PATCH /api/jobs/{job_id}/clips/{clip_id}` and frozen revisions, and honored by Block 6 (`renderer`) when provided while preserving active preset defaults when omitted.

#### Scenario: Valid subtitle_style overrides persist and apply in Block 6 ASS rendering

- **WHEN** an owner patches a clip with `subtitle_style` specifying `vertical_position_pct`, `#RRGGBB` `text_color`, `#RRGGBB` `highlight_color`, `font_size_scale`, `uppercase = true`, or `words_per_caption` and exports the clip
- **THEN** the API validates and persists `subtitle_style` inside `overrides` and Block 6 generates `.ass` subtitles reflecting the custom margin, ASS BGR colors, scaled font size, casing, and caption grouping

#### Scenario: Omitted subtitle_style preserves existing preset defaults and invalid values fail with HTTP 400 or 422

- **WHEN** a clip has no `subtitle_style` override, or a client submits an out-of-range `vertical_position_pct` or malformed hex color
- **THEN** omitting `subtitle_style` renders identically to the chosen `subtitle_preset`, while invalid `subtitle_style` values are rejected with a client validation error
