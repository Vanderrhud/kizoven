# Spec Delta

## ADDED Requirements

### Requirement: Proportional Clip Scaling Preserved Across Persisted JobConfig

Persisting a job's `JobConfig` MUST record whether `min_clips` or `max_clips` was explicitly provided (`explicit_clip_range`) so round-tripping default `JobConfig` values through PostgreSQL JSON storage does not disable duration-proportional clip range scaling in Block 3.

#### Scenario: Default job configuration applies duration-proportional clip scaling after DB round-trip

- **WHEN** a job is created without explicitly specifying `min_clips` or `max_clips`, its `JobConfig` is persisted to PostgreSQL and reloaded by Block 3 on a long-form video
- **THEN** `explicit_clip_range` remains `false` and Block 3 computes proportional `min_clips..max_clips` from `01_meta.json` duration instead of locking to the default `max_clips` value

#### Scenario: Explicit user clip bounds are honored after DB round-trip

- **WHEN** a job is created with an explicit `min_clips` or `max_clips` override, persisted to PostgreSQL, and reloaded by Block 3
- **THEN** `explicit_clip_range` is `true` and Block 3 respects the user's requested clip count bounds
