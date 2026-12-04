# Spec Delta

## MODIFIED Requirements

### Requirement: External URL audio ingestion without available captions
When an external video URL has no available subtitles or caption extraction yields zero segments, the live ingestor SHALL download and transcode the audio stream via `ffmpeg` into a mono 16kHz 32kbps MP3 file at `jobs/<job_id>/01_audio.mp3`, saving `01_meta.json` with `ingest_mode: "audio_first"`, `audio_path: "01_audio.mp3"`, and `caption_path: null`.

#### Scenario: Falling back to compressed audio when YouTube captions are absent
- **WHEN** Block 1 runs on a YouTube URL that has no manual or automatic subtitles
- **THEN** the adapter downloads and transcodes audio to `jobs/<job_id>/01_audio.mp3` (mono, 16kHz, 32kbps)
- **AND** writes `01_meta.json` with `ingest_mode: "audio_first"`, `audio_path: "01_audio.mp3"`, and `caption_path: null`

### Requirement: Automatic job title backfill from ingested metadata
When a job was created without an explicit custom title, the orchestrator SHALL update the job's `title` in PostgreSQL to match the resolved `title` in `01_meta.json` after Block 1 completes.

#### Scenario: Backfilling an untitled job after Block 1 completes
- **WHEN** a job created with `title: null` finishes running Block 1 (`ingestor`)
- **THEN** `GET /api/jobs/{job_id}` returns the job's `title` updated to the ingested media title from `01_meta.json`

## RENAMED Requirements

- FROM: `### Requirement: YouTube URL Two-Stage Transcript-First ingestion`
- TO: `### Requirement: External URL Audio-Always ingestion with optional captions context`

- FROM: `### Requirement: YouTube URL Audio-First automatic fallback`
- TO: `### Requirement: External URL audio ingestion without available captions`
