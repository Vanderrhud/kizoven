# highlight-curation Specification

## Purpose

Ensure Block 3 editorial clip curation adheres to user-selected target clip durations across varied speech pacing and degrades gracefully across multiple non-overlapping clips rather than collapsing to a single clip when candidates run short.

## Requirements

### Requirement: Transcript pacing hint and timestamp arithmetic guidance

The curation prompt SHALL instruct the language model to verify clip duration via transcript timestamp subtraction rather than line count, provide a non-minimal span example, and include a deterministic segment pacing hint derived from the transcript's average segment duration.

#### Scenario: Fast dialogue vs slow speech pacing guidance

- **WHEN** the curator prepares a prompt for a fast-paced transcript versus a slow-paced transcript
- **THEN** the user prompt includes an estimated segment-count range tailored to that transcript's average segment duration for hitting the user's `min_clip_sec..max_clip_sec` target

#### Scenario: Timestamp subtraction rule in system instructions

- **WHEN** system editorial instructions are generated for clip curation
- **THEN** the instructions explicitly require checking `(end_sec - start_sec)` from segment timestamps, state the acceptable minimum floor and hard ceiling, and avoid anchoring the JSON example to a minimal 3-segment span

### Requirement: Bounded single-shot duration repair retry

When initial candidates yield fewer strict duration-compliant clips than `min_clips` on a transcript long enough to satisfy the floor, the curator SHALL issue at most one bounded repair call with actual rejected durations and keep the strictly better result, degrading gracefully if the repair call fails.

#### Scenario: Initial candidates all fall below acceptable duration floor

- **WHEN** the initial language model response produces fewer non-overlapping clips meeting the acceptable floor than `min_clips` on a sufficiently long transcript
- **THEN** the curator executes exactly one repair call listing the rejected candidate durations and adopts the repaired plan if it achieves better compliance or more clips

#### Scenario: Repair call fails or yields invalid output

- **WHEN** the bounded repair call raises a transport/status error or returns invalid output
- **THEN** the curator does not fail the job and returns the resolved initial plan gracefully

#### Scenario: Initial candidates already satisfy minimum compliant clip count

- **WHEN** the initial response already produces at least `min_clips` non-overlapping duration-compliant clips
- **THEN** the curator skips the repair retry and returns immediately without issuing an extra language model call

### Requirement: Multi-clip graceful short-clip fallback

When resolving candidates against transcript segments, the curator SHALL preserve multiple non-overlapping candidates of at least 5 seconds instead of collapsing to one clip whenever strict duration filtering leaves fewer than `min_clips` or zero clips, while still excluding micro-clips under 5 seconds and ceiling-truncated stubs.

#### Scenario: All candidates are short but at least 5 seconds

- **WHEN** every candidate satisfies the hard ceiling and is at least 5 seconds long but below the strict acceptable duration floor
- **THEN** the resolver preserves top-scoring non-overlapping candidates up to the target maximum clip count instead of collapsing to a single clip

#### Scenario: Mixed strict and short candidates fall below minimum clip count

- **WHEN** strict candidates alone produce fewer clips than `min_clips` and non-overlapping short candidates of at least 5 seconds exist
- **THEN** the resolver tops up the accepted list from the highest-scoring non-overlapping short candidates up to `min_clips` while still excluding micro-clips under 5 seconds

#### Scenario: Ceiling-truncated candidates remain excluded from short fallback

- **WHEN** a candidate initially exceeded the hard ceiling and dropped below the acceptable floor after segment-boundary trimming
- **THEN** that candidate is excluded from the short-clip fallback pool

### Requirement: Oversized single-segment clamp fallback preserved

When no candidate meets strict bounds and no within-ceiling candidate of at least 5 seconds is available, the curator SHALL clamp the highest-scored candidate cleanly to word boundaries inside the hard ceiling.

#### Scenario: Single monologue segment exceeds hard ceiling

- **WHEN** only a single transcript segment exceeds the hard ceiling and no alternative candidates exist
- **THEN** the resolver clamps that segment to the latest word boundary within the hard ceiling and emits one valid clip

### Requirement: Proportional Clip Scaling Preserved Across Persisted JobConfig

Persisting a job's `JobConfig` MUST record whether `min_clips` or `max_clips` was explicitly provided (`explicit_clip_range`) so round-tripping default `JobConfig` values through PostgreSQL JSON storage does not disable duration-proportional clip range scaling in Block 3.

#### Scenario: Default job configuration applies duration-proportional clip scaling after DB round-trip

- **WHEN** a job is created without explicitly specifying `min_clips` or `max_clips`, its `JobConfig` is persisted to PostgreSQL and reloaded by Block 3 on a long-form video
- **THEN** `explicit_clip_range` remains `false` and Block 3 computes proportional `min_clips..max_clips` from `01_meta.json` duration instead of locking to the default `max_clips` value

#### Scenario: Explicit user clip bounds are honored after DB round-trip

- **WHEN** a job is created with an explicit `min_clips` or `max_clips` override, persisted to PostgreSQL, and reloaded by Block 3
- **THEN** `explicit_clip_range` is `true` and Block 3 respects the user's requested clip count bounds
