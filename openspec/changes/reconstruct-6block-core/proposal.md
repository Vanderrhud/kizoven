# Proposal

## Why

Core six-block Video Clipper execution in `kizoven-api` currently has verified reliability, concurrency, and data-integrity defects: startup recovery fails active jobs unconditionally, workers lack lease fencing, multi-dub external sources can drift to mismatched audio tracks, distinct local uploads sharing a filename can collide, transient `ffprobe` errors can silently publish muted MP4s, late multi-clip render failures discard earlier valid renders, `1080p` exports can upscale `720p` intermediates, inward trims refetch unnecessarily, persisted `JobConfig` defaults bypass proportional clip scaling, and pre-render draft `PATCH` overrides are not persisted with concurrency protection or matching editor/renderer word boundaries. Stabilizing these six-block fundamentals incrementally under `D-013` makes the backend dependable without introducing unapproved product caps or rewriting the platform.

## What Changes

- **PostgreSQL Job Leases, Heartbeats, Expiry-Only Recovery, and Attempt Fencing**: Add `lease_token` and `lease_expires_at` ownership on active queue/job executions with periodic heartbeat renewal, switch startup and background recovery to expire only stale/unrenewed leases (preserving fail-and-refund settlement on expired leases), and fence database writes and attempt-scoped artifact publication against the active lease token.
- **Full-Duration Credit Preflight**: Upgrade credit preflight on enqueue and run endpoints to check full measured/known source duration (`ceil(duration_sec / 60) * analysis_rate`) whenever source duration is already known before analysis, retaining the minimum one-minute check only when duration is unknown prior to ingest.
- **Audio Track Locking Across Ingestor and Clip Fetcher**: Persist the Ingestor-selected original audio track (`selected_audio_format` and `selected_audio_language`) in `01_meta.json` and honor that locked track when Clip Fetcher resolves external streams.
- **Local Upload Anti-Collision**: Prevent `POST /api/jobs` from deduplicating distinct `uploaded_media` uploads solely by raw filename (`uploads/<filename>`), ensuring every new local upload receives an isolated job record and namespace.
- **Renderer Audio Verification and Independent Per-Clip Publication**: Distinguish `ffprobe` execution/parse failures from verified silent media so transient probe errors fail the clip instead of silently publishing muted exports, and promote and publish each rendered clip independently into `06_render_manifest.json` so later clip failures do not discard earlier valid renders.
- **Honest `1080p` Guard and Inward-Trim Raw Clip Reuse**: Reject or block upscaling `720p` intermediates or `<1080p` sources into `1080p` outputs, ensure resolution upgrades route through `clip_fetcher` when higher-resolution raw media is required, and reuse existing buffered raw clips (`buffer_start_sec..buffer_end_sec`) on inward trims instead of forcing redundant refetches.
- **Curator Proportional Clip Scaling (`explicit_clip_range`)**: Track whether `min_clips`/`max_clips` were explicitly set via `JobConfig.explicit_clip_range` so persisting `JobConfig.model_dump()` in PostgreSQL does not disable duration-proportional clip scaling.
- **Persistent Draft Quick-Fix Overrides, Optimistic Concurrency, and Word-Boundary Parity**: Persist `PATCH /api/jobs/{job_id}/clips/{clip_id}` overrides in `job_clips` for draft (plan-only) clips as well as rendered clips, guard concurrent updates with `expected_head_revision_id` returning `HTTP 409` on conflict, and share a unified word-boundary intersection rule between the clip editor API and the renderer.

**Explicitly Out of Scope (per `D-013`)**:
- Rejected product caps: strict `10s–60m` / `1 GiB` / daily discovery intake limits (keep existing codebase `10s–10800s` bounds), bounded Auto-Export (`3 of 5`), Quick-Fix `±3s` per-edge trim cap, and hard `max_clips = 5` default forcing.
- Parked items: 72-hour automatic deletion scheduler, `no_matches` zero-clip free outcomes, V1 feature-exclusion removals, commercial credit rates, and auto-retry on lease expiry.
- Preserve existing three applications (`D-002`), PostgreSQL (`D-005`), six modular blocks (`D-006`), provider independence (`D-007`), and default `process_mode = "auto"` with existing presets (`angle_preset`, `framing_mode`, `subtitle_preset`, `720p`/`1080p`).

## Capabilities

### New Capabilities

- `audio-track-locking`: Persists the Ingestor-selected original audio format and language in `01_meta.json` and enforces that locked track selection during Clip Fetcher stream resolution.
- `draft-clip-revisions`: Persists pre-render and rendered clip Quick-Fix overrides in `job_clips` with optimistic concurrency via `expected_head_revision_id` (`HTTP 409`) and enforces editor/renderer word-boundary intersection parity.

### Modified Capabilities

- `job-runner-resilience`: Adds PostgreSQL job leases (`lease_token`, `lease_expires_at`), heartbeat renewal, expiry-only crash recovery, and attempt-scoped artifact staging with lease-fenced publication.
- `credit-billing`: Upgrades insufficient-credit preflight to check full known source duration before analysis while preserving the one-minute minimum check when duration is unknown.
- `uploaded-media-isolation`: Prohibits filename-only active job deduplication for `uploaded_media` jobs so distinct local uploads never collide.
- `highlight-curation`: Preserves duration-proportional clip scaling across persisted `JobConfig` round-trips via `explicit_clip_range`.
- `refetch-rerender-artifact-safety`: Updates multi-clip rendering to publish each validated clip independently to `06_render_manifest.json`, adds strict `ffprobe` audio-stream verification to prevent silent mute exports, enforces honest `1080p` export guarding, and enables inward-trim raw clip reuse within buffered bounds.

## Impact

- Affected backend modules in `kizoven-api/`:
  - `app/contracts/schemas.py` (`JobConfig.explicit_clip_range`, `ClipOverridesPatch.expected_head_revision_id`, `MetaArtifact` audio track fields, shared word-intersection helper)
  - `app/storage/db.py` and PostgreSQL schema (`job_queue`/`jobs` lease columns, expiry-only recovery queries, `job_clips` draft upsert + revision token concurrency)
  - `app/orchestrator/runner.py` and `app/main.py` (lease acquisition, heartbeat loop, expiry-only recovery, fenced completion/artifact publication, full-duration credit preflight, honest `1080p` routing)
  - `app/api/routes.py` (upload anti-collision on `POST /api/jobs`, persistent draft `PATCH` with `409` revision guard, unified editor word intersection, honest `1080p` validation)
  - `app/blocks/ingestor.py`, `app/blocks/curator.py`, `app/blocks/clip_fetcher.py`, `app/blocks/renderer.py`
- Affected documentation: `docs/static/DECISIONS.md` (`D-013`, `D-012` moved to Inactive), `docs/living/ARCHITECTURE.md`, and `docs/temporary/research/production-architecture-rethink.md`.
