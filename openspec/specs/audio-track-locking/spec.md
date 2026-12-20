# audio-track-locking Specification

## Purpose

Locks the original-language audio track chosen during ingestion and propagates that selection to clip fetching so multi-dub external video sources export audio matching the transcribed language.

## Requirements

### Requirement: Ingestor Persists Selected Audio Track Identity

When ingesting an external video source, Block 1 MUST persist the selected original audio format identifier (`selected_audio_format`) and audio track language (`selected_audio_language`) in `01_meta.json` whenever an audio track is selected from source metadata.

#### Scenario: Multi-dub source seals original audio format and language

- **WHEN** ingestion inspects an external video source exposing both an original-language audio track and one or more dubbed audio tracks
- **THEN** `01_meta.json` records `selected_audio_format` identifying the original non-dubbed audio format selector and `selected_audio_language` matching that original track

#### Scenario: Source without explicit track language leaves language unset cleanly

- **WHEN** ingestion processes a source whose metadata exposes no explicit audio language tag
- **THEN** `01_meta.json` records the resolved audio format selector when available and leaves `selected_audio_language` as `null` without failing ingestion

### Requirement: Clip Fetcher Honors Locked Audio Track Selector

When resolving external audio streams for clip extraction, Block 4 MUST prioritize `selected_audio_format` (and `selected_audio_language` when resolving format metadata) from `01_meta.json` instead of unconditionally falling back to generic `bestaudio`, while falling back safely only when the locked selector is unavailable or absent.

#### Scenario: Multi-dub clip fetch resolves locked original audio stream

- **WHEN** `01_meta.json` specifies `selected_audio_format` and `selected_audio_language` for a multi-dub external video and Block 4 fetches clip media
- **THEN** Block 4 requests and muxes the locked original-language audio stream rather than an arbitrary dubbed `bestaudio` stream

#### Scenario: Legacy metadata without locked audio fields falls back gracefully

- **WHEN** Block 4 runs against an existing `01_meta.json` where `selected_audio_format` and `selected_audio_language` are absent or `null`
- **THEN** Block 4 falls back to its default audio selection strategy without raising an error
