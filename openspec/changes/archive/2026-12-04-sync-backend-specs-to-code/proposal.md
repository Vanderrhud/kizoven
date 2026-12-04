# Proposal: Sync Backend OpenSpec Specs to Verified Code

## Why

After consolidating OpenSpec into Kezoven Desk, five backend specs (`job-orchestrator`, `media-ingestor`, `speech-transcriber`, `highlight-curator`, and `segment-clip-fetcher`) still contain pre-mapping wording (`SQLite`, `Groq`, `AssemblyAI`, `±5s` buffer, `Two-Stage Transcript-First`) that no longer matches the verified `kezoven-api` codebase (`fa65cd5`). Aligning these specs removes brownfield drift so future changes start from an accurate baseline.

## What Changes

- Sync `job-orchestrator` requirements and purpose to pure PostgreSQL 16 persistence (removing legacy SQLite wording).
- Sync `media-ingestor` requirements and purpose to Audio-Always ingestion (`01_audio.mp3` with optional `01_captions.json` context) and PostgreSQL title backfill.
- Sync `segment-clip-fetcher` requirements and purpose to frame-accurate slicing without the legacy `±5s` buffer.
- Update stale `## Purpose` summaries in `speech-transcriber` and `highlight-curator` (alongside the three capabilities above) to match Deepgram Nova-3 and provider-neutral Gemini curation.

## Capabilities

### New Capabilities

<!-- None -->

### Modified Capabilities

- `job-orchestrator`: Rename SQLite persistence requirement to PostgreSQL and remove stale SQLite wording in the transactional queue requirement.
- `media-ingestor`: Rename caption-first/fallback requirements to Audio-Always ingestion and update title backfill persistence wording to PostgreSQL.
- `segment-clip-fetcher`: Rename keyframe-buffered requirement to frame-accurate download window calculation and update buffered scenario/requirement wording.

## Impact

- **Impacted repo**: Kezoven Desk (`openspec/specs/`). No runtime or code changes in `kezoven-api` (verified at commit `fa65cd5`, `93 passed`).
