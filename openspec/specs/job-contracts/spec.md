# job-contracts Specification

## Purpose
Defines the typed inter-block JSON artifact contracts, per-job workspace layout, and pluggable adapter registry so all six Auto-Clipper Lego blocks can be developed, tested, and swapped independently.

## Requirements

### Requirement: Per-job workspace artifact layout
The system SHALL organize all artifacts for a job inside a dedicated directory `jobs/<job_id>/` using fixed canonical filenames and subdirectories (`01_meta.json`, `02_transcript.json`, `03_clips_plan.json`, `clips_raw/`, `04_crop_plan.json`, `output/`).

#### Scenario: Creating a new job workspace
- **WHEN** a new job is initialized with a unique `job_id`
- **THEN** the system creates `jobs/<job_id>/`, `jobs/<job_id>/clips_raw/`, and `jobs/<job_id>/output/`
- **AND** rejects any `job_id` containing path traversal characters outside `[a-zA-Z0-9_-]`

### Requirement: Typed JSON contract for Block 1 (`01_meta.json`)
The system SHALL validate `01_meta.json` with required fields `job_id`, `source_type` (`youtube_url`, `external_url`, or `uploaded_media`), `source_uri`, `title`, `duration_sec`, `ingest_mode` (`audio_first` or `transcript_first`), and optional fields for `caption_path`, `audio_path`, `detected_language`, `thumbnail_url`, `channel`, `source_width`, `source_height`, `description_summary`, `chapters`, and `heatmap_peaks`.

#### Scenario: Validating a valid metadata artifact
- **WHEN** a Block 1 adapter writes a JSON payload containing all required metadata fields with non-negative `duration_sec`, `source_type`, and optional `heatmap_peaks`, `chapters`, and `source_width`/`source_height`
- **THEN** schema validation succeeds and persists `01_meta.json` atomically

#### Scenario: Rejecting malformed metadata
- **WHEN** a Block 1 payload omits `source_type` or provides a negative `duration_sec`
- **THEN** schema validation fails with a structured validation error and does not overwrite an existing valid artifact

### Requirement: Typed JSON contract for Block 2 (`02_transcript.json`)
The system SHALL validate `02_transcript.json` with `provider`, `language`, `stage` (`coarse_caption` or `word_precise`), and a list of `segments` where each segment contains `id`, `start`, `end`, `text`, optional `speaker`, and optional word-level `words` (`word`, `start`, `end`, optional `speaker`).

#### Scenario: Saving word-level diarized transcript
- **WHEN** a Block 2 adapter outputs segments containing word-level timestamps and speaker labels
- **THEN** validation succeeds and preserves both segment IDs (for compact LLM curation) and word-level timing (for subtitle rendering)

### Requirement: Typed JSON contract for Block 3 (`03_clips_plan.json`)
The system SHALL validate `03_clips_plan.json` with `provider`, `model`, optional `target_max_clips` (`1..100`), and `clips` containing `clip_id`, `title`, `hook`, `virality_score` (`0..100`), `start`, `end` (`end > start`), `segment_ids`, `spans` (ordered `ClipSpan` items), optional `suggested_framing`, `reason`, `social_caption`, `hashtags`, and `broll_queries`.

#### Scenario: Rejecting invalid clip time bounds
- **WHEN** a Block 3 payload contains a clip whose `end` is less than or equal to `start` or whose `virality_score` is outside `0..100`
- **THEN** schema validation rejects the payload with a validation error

#### Scenario: Validating a multi-span jump-cut clip candidate
- **WHEN** Block 3 outputs a `ClipCandidate` with two non-overlapping `spans` (`10.0s..25.0s` and `40.0s..60.0s`) and `suggested_framing: "single_smart"`
- **THEN** schema validation succeeds and preserves both `spans` and `start: 10.0`, `end: 60.0` in `03_clips_plan.json`

#### Scenario: Validating explicit primary clip count alongside Reserve Pool candidates
- **WHEN** Block 3 writes `03_clips_plan.json` with `target_max_clips: 4` and `6` ranked `ClipCandidate` items (4 primary + 2 reserve)
- **THEN** schema validation succeeds, preserves `target_max_clips: 4`, and remains backward-compatible when legacy `03_clips_plan.json` files omit `target_max_clips`

### Requirement: Typed JSON contract for Block 4 (`04_clips_raw.json`) and Block 5 (`04_crop_plan.json`)
The system SHALL validate fetched clip manifests (`clip_id`, `raw_path`, `buffer_start_sec`, `buffer_end_sec`, `trim_start_sec`, `trim_end_sec`) and crop plans (`clip_id`, `source_width`, `source_height`, `shots` with `start`, `end`, `layout` in `single_face`/`center_crop`/`fit_blur` (plus parked legacy `split_screen`), and normalized crop regions).

#### Scenario: Validating discrete shot crop plan
- **WHEN** a Block 5 adapter produces a crop plan containing one or more discrete shots with valid layout modes
- **THEN** schema validation succeeds and writes `04_crop_plan.json`

### Requirement: Typed JSON contract for Block 6 (`06_render_manifest.json`)
The system SHALL validate `06_render_manifest.json` with `renderer_adapter` and a list of rendered outputs containing `clip_id`, `subtitle_path`, `output_path`, `duration_sec`, `file_size_bytes`, and optional `poster_path` (`str | None = None`), remaining backward-compatible with legacy manifests that omit `poster_path`.

#### Scenario: Recording completed rendered outputs
- **WHEN** a Block 6 adapter completes rendering one or more clips
- **THEN** schema validation succeeds and records output paths relative to the job directory

#### Scenario: Recording completed rendered outputs with poster paths
- **WHEN** a Block 6 adapter completes rendering one or more clips and writes poster images
- **THEN** schema validation succeeds and records `output_path`, `subtitle_path`, and `poster_path` relative to the job directory (e.g., `output/clip_01.jpg`)

#### Scenario: Validating legacy render manifests without `poster_path`
- **WHEN** the system reads an existing `06_render_manifest.json` whose items omit `poster_path`
- **THEN** schema validation succeeds with `poster_path` defaulting to `None`

### Requirement: Pluggable block adapter registry
The system SHALL maintain an ordered registry of all 6 Lego blocks (`ingestor`, `transcriber`, `curator`, `clip_fetcher`, `reframer`, `renderer`), where each block exposes its name, description, registered adapters, active adapter name, and whether it is a `stub` or `live` implementation.

#### Scenario: Listing registered Lego blocks and adapters
- **WHEN** a caller queries the adapter registry
- **THEN** the system returns all 6 blocks in pipeline order along with each block's active adapter metadata and implementation mode (`stub` or `live`)

### Requirement: Extensible per-job configuration contract (`JobConfig`)
The system SHALL validate and persist an extensible `JobConfig` object on every job covering `process_mode` (`auto` or `review`), `min_clips` (`1..100`), `max_clips` (`1..100` with `min_clips <= max_clips`), `min_clip_sec`, `max_clip_sec`, `angle_preset`, `custom_brief`, `keyterms` (list of optional domain/speaker terms, default `[]`), `framing_mode` (`single_smart` or `fit_blur`), `subtitle_preset`, `output_resolution` (`720p` or `1080p`), and optional `selected_clip_ids`.

#### Scenario: Defaulting omitted `JobConfig` fields on job creation
- **WHEN** a job is created without explicit `job_config` overrides (or only with top-level `min_clip_sec` and `max_clip_sec`)
- **THEN** the system populates a valid `JobConfig` with canonical defaults (`min_clips`, `max_clips`, and `keyterms: []`) and synchronizes `min_clip_sec` and `max_clip_sec`

#### Scenario: Persisting user-supplied `keyterms` in `JobConfig`
- **WHEN** a job is created with `job_config: {"keyterms": ["Deepgram", "Antigravity"]}`
- **THEN** schema validation succeeds and persists `keyterms` on the job record

#### Scenario: Rejecting invalid `JobConfig` parameters
- **WHEN** a caller provides an unsupported `framing_mode`, an unsupported `subtitle_preset`, `max_clips < 1`, or `min_clips > max_clips`
- **THEN** schema validation fails with a structured validation error

### Requirement: Per-clip polish override contract (`WordEdit` and `ClipOverrides`)
The system SHALL define typed Pydantic v2 models `WordEdit` (`start_ms: int >= 0`, `end_ms: int > start_ms`, `text: str`) and `ClipOverrides` (`subtitle_preset`, `framing_mode`, `output_resolution`, `trim_start_sec`, `trim_end_sec`, and `word_edits: list[WordEdit]`) for non-destructive per-clip polish edits.

#### Scenario: Validating a valid `ClipOverrides` payload with timestamp-anchored `WordEdit`
- **WHEN** a caller provides `ClipOverrides` containing `subtitle_preset: "clean_karaoke"`, `trim_start_sec: 12.5`, and `word_edits: [{"start_ms": 14200, "end_ms": 14550, "text": "Klipers"}]`
- **THEN** schema validation succeeds and preserves exact millisecond anchors

#### Scenario: Rejecting invalid `WordEdit` timestamp bounds
- **WHEN** a caller provides a `WordEdit` with `end_ms <= start_ms` or negative `start_ms`
- **THEN** schema validation fails with a structured validation error
