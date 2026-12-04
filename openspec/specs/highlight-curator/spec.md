# highlight-curator Specification

## Purpose
Delivers live Block 3 (`curator`) provider-neutral LLM editorial highlight selection (with Gemini primary) using compact segment-ID prompts enriched with metadata context and deterministic Python timestamp locking from `02_transcript.json`.

## Requirements

### Requirement: Live Block 3 adapter registration
The system SHALL register `multi_llm_curator` (`mode: "live"`) as the default active adapter for Block 3 (`curator`) while retaining `stub_curator` (`mode: "stub"`) in the block's available adapters list.

#### Scenario: Querying Block 3 registration metadata
- **WHEN** a client requests `GET /api/blocks`
- **THEN** Block 3 (`curator`) reports `active_adapter: "multi_llm_curator"` and `mode: "live"`
- **AND** `available_adapters` includes both `multi_llm_curator` and `stub_curator`

### Requirement: Compact segment-ID prompt formatting and deterministic timestamp locking
The live curator SHALL enrich prompts with `01_meta.json` (`title`, `channel`, `duration_sec`, `description_summary`, `chapters`, `heatmap_peaks`), optional `01_captions.json` context, and compact `02_transcript.json` lines using `=== TIME WINDOW k ===` sections for videos `> 40` minutes, locking contiguous or multi-span (`spans`) segment IDs deterministically to `02_transcript.json` timestamps.

#### Scenario: Locking clip timestamps to matched transcript segments
- **WHEN** the LLM returns a candidate clip referencing contiguous segment IDs `["S002", "S003"]` or multi-span jump-cut `spans`
- **THEN** the curator locks each span's `start` and `end` to the exact segment timestamps in `02_transcript.json` and records `start`, `end`, and `spans` in `03_clips_plan.json`

### Requirement: Gemini primary highlight curation with language-adaptive system prompt
When `GEMINI_API_KEY` is configured, the provider-neutral live curator SHALL use the configured rolling model alias (default `gemini-flash-latest` with same-vendor `gemini-flash-lite-latest` fallback), build a language- and content-agnostic 1-span-first guiding prompt, request up to `min(100, target_max_clips + 2)` ranked highlights, and write `03_clips_plan.json` with `target_max_clips` and optional `suggested_framing`.

#### Scenario: Curating highlights via Gemini primary
- **WHEN** Block 3 runs on a job with `02_transcript.json`, `01_meta.json`, `GEMINI_API_KEY` configured, and an effective clip target of `min_clips: 2`, `max_clips: 4`
- **THEN** the adapter builds a 1-span-first guiding prompt enriched with `01_meta.json` (`heatmap_peaks`, `chapters`), requests up to `6` (`4 + 2`) distinct highlights, locks segment timestamps, and writes `03_clips_plan.json` with `target_max_clips: 4`

### Requirement: Actionable error when no LLM API key is configured
When `GEMINI_API_KEY` (the active configured LLM provider key) is empty, the live curator SHALL fail with a clear error message naming `GEMINI_API_KEY`.

#### Scenario: Failing clearly when no LLM API key is present
- **WHEN** Block 3 runs while `GEMINI_API_KEY` is empty
- **THEN** Block 3 transitions to `failed` and records an `error_message` instructing the user to set `GEMINI_API_KEY` in `.env`

### Requirement: Configurable per-job clip duration range enforcement
The live curator SHALL accept `[min_clip_sec, max_clip_sec]` from `JobConfig` (default `30.0..75.0`s) bounded by `hard_ceiling = max_clip_sec + min(15.0, max_clip_sec * 0.20)`. Candidates within `hard_ceiling` SHALL keep their full story arc, while oversized candidates SHALL be trimmed backward at `segment_ids` boundaries to `<= hard_ceiling` and discarded below `max(5.0, min_clip_sec * 0.8)` (with a safe clamp fallback only if all candidates would be rejected).

#### Scenario: Expanding or trimming segment boundaries to fit requested duration range
- **WHEN** a job specifies `min_clip_sec: 30.0` and `max_clip_sec: 75.0` (`hard_ceiling: 90.0s`) and the LLM selects a complete story arc across segments `S001..S004` totaling `81.0` seconds
- **THEN** the curator preserves the full `S001..S004` story arc (`81.0` seconds) without cutting off `S004` mid-story

#### Scenario: Trimming an oversized candidate cleanly at segment boundaries
- **WHEN** a job specifies `min_clip_sec: 30.0` and `max_clip_sec: 75.0` (`hard_ceiling: 90.0s`) and the LLM returns a candidate spanning segments totaling `145.0` seconds
- **THEN** the curator trims trailing segments cleanly at segment boundaries so the resolved clip duration is `<= 90.0` seconds without cutting mid-sentence

#### Scenario: Applying safe clamp fallback when every candidate exceeds hard ceiling on its first segment
- **WHEN** the transcript contains only a single `120.0`-second segment and `max_clip_sec` is `60.0` (`hard_ceiling: 72.0s`)
- **THEN** instead of failing the job with zero candidates, the curator clamps the highest-scored candidate cleanly to `<= 72.0` seconds

### Requirement: Deterministic anti-overlap filtering and ready-to-post social metadata
The live curator SHALL sort resolved candidate clips by `virality_score` descending, discard any lower-ranked candidate overlapping more than `25%` with an accepted clip, retain up to `min(100, target_max_clips + 2)` ranked clips (where `target_max_clips` is auto-computed from `01_meta.json.duration_sec` via proportional dynamic ranges when not manually overridden), record `target_max_clips`, and populate `reason`, `social_caption`, `hashtags`, `spans`, and optional `suggested_framing`.

#### Scenario: Filtering out an overlapping lower-scored candidate clip
- **WHEN** the LLM returns two candidate clips `A` (`10.0s..60.0s`, score `92`) and `B` (`20.0s..65.0s`, score `85`) that overlap by `40.0s` (`>25%` of clip `B`'s `45.0s` duration)
- **THEN** the curator keeps clip `A` and discards clip `B`

#### Scenario: Populating per-job `JobConfig` curation settings and social metadata
- **WHEN** Block 3 runs with `ctx.job_config` specifying `angle_preset`, `custom_brief`, and dynamic or explicit `min_clips..max_clips`
- **THEN** the prompt incorporates the job's settings and `01_meta.json` context, returns non-overlapping clips up to `min(100, target_max_clips + 2)`, and records `target_max_clips`, `reason`, `social_caption`, `hashtags`, `spans`, and `suggested_framing` in `03_clips_plan.json`

### Requirement: Conservative multi-span jump-cut editorial guardrails
For multi-span clips (`len(spans) > 1`), the live curator SHALL normalize spans deterministically by dropping any micro-span shorter than `10.0` seconds, retaining at most the first `2` spans, and collapsing a post-trim multi-span clip to a single span if its second span shrinks below `10.0` seconds, while exempting single-span clips from the `10.0`-second multi-span floor.

#### Scenario: Dropping a micro-span from a multi-span candidate
- **WHEN** the LLM returns a 2-span clip consisting of a `42.0`-second opening span and a `4.0`-second trailing span
- **THEN** the curator drops the `4.0`-second micro-span and retains the clean single-span `42.0`-second clip

#### Scenario: Capping a 3-span candidate to the first two spans
- **WHEN** the LLM returns a 3-span clip where each span is `20.0` seconds long and `max_clip_sec` is `75.0`
- **THEN** the curator keeps only the first `2` spans (`40.0` seconds total) so the clip has at most one jump-cut

#### Scenario: Preserving a valid short single-span clip below 10 seconds
- **WHEN** a job specifies `min_clip_sec: 5.0` and the LLM returns a single-span clip of `7.5` seconds
- **THEN** the curator preserves the single-span `7.5`-second clip without applying the `10.0`-second multi-span floor

### Requirement: Source duration probe endpoint (`POST /api/probe`) with proportional clip range options
The system SHALL expose `POST /api/probe` accepting a source URL (validated with DNS Anti-SSRF) or duration metadata and returning `title`, `duration_sec`, `thumbnail_url`, `channel`, and a list of proportional `clip_range_options` (`min_clips`, `max_clips`, `label`) calculated from the source video's duration and target clip duration.

#### Scenario: Probing a source URL before job creation
- **WHEN** a client sends `POST /api/probe` with a valid external video URL and target clip duration `[30, 75]`
- **THEN** the API returns HTTP `200` with `duration_sec`, `title`, `thumbnail_url`, and proportional `clip_range_options` tailored to that video's duration
