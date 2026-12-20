# Spec Delta

## ADDED Requirements

### Requirement: Lightweight Subtitle Style Overrides in ClipOverrides

`ClipOverrides` MUST support an optional `subtitle_style` object containing lightweight styling parameters (`vertical_position_pct`, `text_color`, `highlight_color`, `font_size_scale`, `uppercase`, `words_per_caption`), persisted through `PATCH /api/jobs/{job_id}/clips/{clip_id}` and frozen revisions, and honored by Block 6 (`renderer`) when provided while preserving active preset defaults when omitted.

#### Scenario: Valid subtitle_style overrides persist and apply in Block 6 ASS rendering

- **WHEN** an owner patches a clip with `subtitle_style` specifying `vertical_position_pct`, `#RRGGBB` `text_color`, `#RRGGBB` `highlight_color`, `font_size_scale`, `uppercase = true`, or `words_per_caption` and exports the clip
- **THEN** the API validates and persists `subtitle_style` inside `overrides` and Block 6 generates `.ass` subtitles reflecting the custom margin, ASS BGR colors, scaled font size, casing, and caption grouping

#### Scenario: Omitted subtitle_style preserves existing preset defaults and invalid values fail with HTTP 400 or 422

- **WHEN** a clip has no `subtitle_style` override, or a client submits an out-of-range `vertical_position_pct` or malformed hex color
- **THEN** omitting `subtitle_style` renders identically to the chosen `subtitle_preset`, while invalid `subtitle_style` values are rejected with a client validation error
