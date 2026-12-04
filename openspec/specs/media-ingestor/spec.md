# media-ingestor Specification

## Purpose
Provides live Audio-Always media ingestion (`01_audio.mp3`), metadata/heatmap/chapter extraction, and optional sanitized native captions context (`01_captions.json`) for Block 1 (`ingestor`) across external URLs and `uploaded_media`.

## Requirements

### Requirement: Live Block 1 adapter registration
The system SHALL register `ytdlp_local_ingestor` (`mode: "live"`) as the default active adapter for Block 1 (`ingestor`) while retaining `stub_ingestor` (`mode: "stub"`) in the block's available adapters list.

#### Scenario: Querying Block 1 registration metadata
- **WHEN** a client requests `GET /api/blocks`
- **THEN** Block 1 (`ingestor`) reports `active_adapter: "ytdlp_local_ingestor"` and `mode: "live"`
- **AND** `available_adapters` includes both `ytdlp_local_ingestor` and `stub_ingestor`

### Requirement: External URL Audio-Always ingestion with optional captions context
For a job with an external URL (`youtube_url` or `external_url`), the live ingestor SHALL probe source metadata via `yt-dlp`, always extract original native audio into `01_audio.mp3` (mono 16kHz 32kbps, `ingest_mode: "audio_first"`), deterministically extract `heatmap_peaks` (`value >= 0.75`), `chapters`, `description_summary`, and `source_width`/`source_height`, and additionally save sanitized native captions to `01_captions.json` when available for Block 3 context.

#### Scenario: Ingesting a YouTube video that has captions
- **WHEN** Block 1 runs on an external video URL that provides native captions and audience retention heatmap metadata
- **THEN** the adapter extracts `01_audio.mp3`, writes sanitized non-overlapping cues to `01_captions.json`, and saves `01_meta.json` with `ingest_mode: "audio_first"`, `audio_path: "01_audio.mp3"`, `caption_path: "01_captions.json"`, `heatmap_peaks`, `chapters`, and `source_width`/`source_height`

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

### Requirement: Strict anti-auto-translate filter and native language caption priority
When selecting a caption track for `01_captions.json`, the live ingestor SHALL reject any track containing `tlang=` (machine translation), select native tracks without hardcoded `id`/`en` bias, clamp overlapping cue timestamps (`cues[i].end = min(cues[i].end, cues[i+1].start)`), strip noise tags (`[MUSIC]`, `[AUDIENCE]`, `♪`), and discard tracks that fail minimum speech density.

#### Scenario: Rejecting YouTube machine auto-translated `tlang=` captions on an English video
- **WHEN** Block 1 runs on an English video (`language: "en"`) whose `automatic_captions` contains both an auto-translated `"id"` track (`...&tlang=id`) and an original `"en"` track (without `tlang=`)
- **THEN** `select_caption_track` rejects the `tlang=id` track, selects the native `"en"` track, clamps overlapping cues and strips `[MUSIC]`/`♪` noise tags, and records `detected_language: "en"` in `01_meta.json`

#### Scenario: Falling back to `audio_first` when only machine-translated captions exist
- **WHEN** Block 1 runs on a video whose only available caption tracks contain `tlang=` machine translation parameters
- **THEN** the ingestor ignores the machine-translated tracks, writes `01_audio.mp3`, and records `caption_path: null` and `ingest_mode: "audio_first"` in `01_meta.json`

### Requirement: Anti-abuse guards for livestreams and maximum 3-hour duration
The live ingestor SHALL validate external URLs against DNS-resolved Anti-SSRF rules (rejecting non-HTTP/HTTPS schemes and any hostname resolving to loopback, private, link-local `169.254.0.0/16`, multicast, or reserved IPs) and SHALL reject active livestreams, sources shorter than `MIN_SOURCE_DURATION_SEC` (default `10.0` seconds), and sources longer than `MAX_SOURCE_DURATION_SEC` (default `10,800` seconds / 3 hours).

#### Scenario: Rejecting an active YouTube livestream
- **WHEN** Block 1 probes an external video URL where `is_live` is `True`
- **THEN** Block 1 fails immediately with an error message stating that active livestreams are not supported

#### Scenario: Rejecting a video longer than 3 hours (`10,800` seconds)
- **WHEN** Block 1 probes an external video URL or uploaded media file with `duration_sec > 10800` or `duration_sec < 10.0`
- **THEN** Block 1 fails immediately with an error message stating that the source duration violates the allowed `10s..10800s` bounds

#### Scenario: Blocking an SSRF URL resolving to a private or loopback IP
- **WHEN** Block 1 or `POST /api/probe` is given a URL whose hostname resolves to `127.0.0.1`, `10.0.0.1`, or `169.254.169.254`
- **THEN** the system rejects the URL immediately before invoking `yt-dlp`

### Requirement: Cloud R2 `uploaded_media` ingestion
For a job with `source_type: "uploaded_media"`, the live ingestor SHALL fetch or resolve the uploaded media object via `StorageAdapter`, verify via `ffprobe` that the file contains a valid video stream (`width > 0` and `height > 0`) and duration within `[min_duration_sec, max_duration_sec]`, extract mono 16kHz 32kbps audio into `01_audio.mp3`, and save `01_meta.json` with `source_type: "uploaded_media"`, `ingest_mode: "audio_first"`, and `audio_path: "01_audio.mp3"`.

#### Scenario: Ingesting an uploaded media object from storage
- **WHEN** Block 1 runs on a job with `source_type: "uploaded_media"` and an existing uploaded video file containing a valid video stream in storage
- **THEN** the adapter probes `duration_sec`, `source_width`, and `source_height`, extracts `01_audio.mp3` (16kHz mono 32kbps), and writes `01_meta.json` with `ingest_mode: "audio_first"`

#### Scenario: Rejecting an audio-only uploaded file lacking a video stream
- **WHEN** Block 1 runs on a job with `source_type: "uploaded_media"` whose `ffprobe` streams contain only audio and no video stream (`source_width` or `source_height` is missing)
- **THEN** Block 1 fails immediately with an error containing `AUDIO_ONLY_NOT_SUPPORTED` before invoking downstream STT/reframer/renderer blocks

### Requirement: Bounded source probe with classified failures
`POST /api/probe` for an external URL SHALL complete or fail within a configurable probe timeout (default 25 seconds) and SHALL NOT wait for the full ingestion timeout. On failure it SHALL return a structured error with `error_code` and a human-readable Indonesian `user_message` that never mentions internal infrastructure (VPS, E2B, yt-dlp).

#### Scenario: Probe is blocked by the source platform
- **WHEN** the probe is rejected with a bot-block or sign-in challenge
- **THEN** the endpoint returns a non-5xx error with `error_code` `source_blocked` and a `user_message` suggesting retry or creating the project without metadata

#### Scenario: Probe exceeds the time budget
- **WHEN** metadata is not returned within the probe timeout
- **THEN** the endpoint returns within that timeout with `error_code` `probe_timeout` and the in-flight subprocess is terminated

#### Scenario: Probe succeeds
- **WHEN** metadata is returned in time
- **THEN** the endpoint returns title, duration, thumbnail, channel, and `clip_range_options` unchanged from current behavior

### Requirement: Cancellable local media subprocesses
Local `yt-dlp` and `ffmpeg` subprocesses started by the live ingestor SHALL be terminated promptly when their job is cancelled, and a cancelled job SHALL NOT keep consuming the global execution slot after cancellation.

#### Scenario: Cancelling a job during a local ingest
- **WHEN** a job is cancelled while a local `yt-dlp` subprocess is running
- **THEN** the subprocess is terminated within 5 seconds and the execution slot is released
