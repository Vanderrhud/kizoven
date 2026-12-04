# speech-transcriber Specification

## Purpose
Delivers live Block 2 (`transcriber`) speech-to-text processing that transcribes `01_audio.mp3` (`audio_first`) via Deepgram Nova-3 with word-level timestamps, speaker diarization, and sentence-boundary segmentation.

## Requirements

### Requirement: Live Block 2 adapter registration
The system SHALL register `multi_provider_transcriber` (`mode: "live"`) as the default active adapter for Block 2 (`transcriber`) while retaining `stub_transcriber` (`mode: "stub"`) in the block's available adapters list.

#### Scenario: Querying Block 2 registration metadata
- **WHEN** a client requests `GET /api/blocks`
- **THEN** Block 2 (`transcriber`) reports `active_adapter: "multi_provider_transcriber"` and `mode: "live"`
- **AND** `available_adapters` includes both `multi_provider_transcriber` and `stub_transcriber`

### Requirement: Deepgram Nova-3 primary transcription with speaker diarization
The live transcriber SHALL transcribe `01_audio.mp3` via Deepgram `nova-3` (`diarize_model=latest`, `utterances=true`, never `diarize=true`), using Cloud-to-Cloud R2 presigned URLs in `r2` mode with language-agnostic detection, forwarding sanitized `ctx.job_config.keyterms`, and splitting long utterances at sentence boundaries into `word_precise` segments in `02_transcript.json`.

#### Scenario: Transcribing `01_audio.mp3` via Deepgram
- **WHEN** Block 2 runs on a job with `DEEPGRAM_API_KEY` configured and `01_audio.mp3` available in R2 or workspace storage
- **THEN** the adapter calls Deepgram's `/v1/listen` API with `model=nova-3&smart_format=true&diarize_model=latest&utterances=true` (sending JSON `{"url": "<presigned_r2_url>"}` when in R2), splits long utterances at sentence boundaries into `~2–10s` segments, and writes `02_transcript.json` (`provider: "deepgram"`, `stage: "word_precise"`)

#### Scenario: Splitting a long continuous utterance at sentence boundaries
- **WHEN** Deepgram returns a 28-second utterance containing three sentences separated by `.`, `?`, or `!`
- **THEN** the Sentence-Boundary Segmenter splits the utterance into three distinct `TranscriptSegment` items (`S001`, `S002`, `S003`) with exact word-aligned `start` and `end` timestamps

#### Scenario: Transcribing `01_audio.mp3` via Deepgram with user-provided `keyterms`
- **WHEN** Block 2 runs on a job with `DEEPGRAM_API_KEY` configured and `ctx.job_config.keyterms = ["Antigravity", "bad,term:2", "Klipers"]`
- **THEN** the adapter sanitizes `keyterms` (dropping malformed comma/`:weight` entries), appends `keyterm=Antigravity&keyterm=Klipers` to the Deepgram `/v1/listen` URL, and writes `02_transcript.json` (`provider: "deepgram"`, `stage: "word_precise"`)

### Requirement: Actionable error when no STT API key is configured for `audio_first`
When `DEEPGRAM_API_KEY` is not configured, the live transcriber SHALL fail with an actionable error message instructing the user to configure `DEEPGRAM_API_KEY`.

#### Scenario: Failing clearly on `audio_first` without API keys
- **WHEN** Block 2 runs while `DEEPGRAM_API_KEY` is empty
- **THEN** Block 2 transitions to `failed` and records an `error_message` instructing the user to set `DEEPGRAM_API_KEY` in `.env`
