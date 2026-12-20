# Tasks

## 1. Shared Data Contracts and Curator Proportional Clip Scaling

- [x] 1.1 Extend `kizoven-api/app/contracts/schemas.py` with `JobConfig.explicit_clip_range`, `MetaArtifact.selected_audio_format` / `selected_audio_language`, `ClipOverridesPatch.expected_head_revision_id`, raw clip height/buffer metadata fields, and a shared word-span boundary intersection helper; verify with unit tests covering `JobConfig` DB round-trips and boundary-crossing word projection.
- [x] 1.2 Update `kizoven-api/app/blocks/curator.py` to honor `JobConfig.explicit_clip_range` instead of `model_fields_set` when deciding whether to run duration-proportional clip scaling; verify with unit tests confirming default persisted configs scale proportionally while explicit `min_clips`/`max_clips` overrides are respected.

## 2. PostgreSQL Job Leases, Heartbeats, Expiry-Only Recovery, and Attempt Fencing

- [x] 2.1 Add `lease_token` and `lease_expires_at` columns and lease-fenced queue/job repository operations (claim with lease, heartbeat renewal, fenced completion/failure, and expiry-only recovery queries) in `kizoven-api/app/storage/db.py`; verify with PostgreSQL repository tests proving stale lease writes are rejected and active leases are not expired.
- [x] 2.2 Wire lease acquisition, periodic heartbeat renewal, expiry-only `startup_recover()` / `reconcile_stale_jobs()` with idempotent refund settlement, and attempt-scoped staging + lease-fenced artifact publication in `kizoven-api/app/orchestrator/runner.py` and `kizoven-api/app/main.py`; verify with orchestrator tests covering healthy lease survival across startup recovery, expired lease fail-and-refund, and superseded attempt publication blocking.

## 3. Full-Duration Credit Preflight and Local Upload Anti-Collision

- [x] 3.1 Upgrade credit preflight in `kizoven-api/app/orchestrator/runner.py` (and enqueue/run routes as needed) to check `ceil(duration_sec / 60) * analysis_rate` whenever source duration is known prior to analysis, falling back to 1 analysis minute when duration is unknown; verify with billing/API tests covering known-duration `402` rejection, known-duration pass, and unknown-duration fallback.
- [x] 3.2 Update `POST /api/jobs` in `kizoven-api/app/api/routes.py` so `uploaded_media` requests never deduplicate against active jobs solely by filename/`uploads/<filename>` URI while preserving URL deduplication; verify with API tests submitting two active local uploads with the same filename and asserting distinct `job_id`s.

## 4. Audio Track Locking, Honest 1080p Guard, and Inward-Trim Reuse

- [x] 4.1 Persist `selected_audio_format` and `selected_audio_language` from Block 1 (`kizoven-api/app/blocks/ingestor.py`) into `01_meta.json` and honor them during external stream resolution in Block 4 (`kizoven-api/app/blocks/clip_fetcher.py`); verify with unit tests covering multi-dub track locking and legacy metadata fallback.
- [x] 4.2 Preserve true buffered window bounds (`buffer_start_sec`, `buffer_end_sec`) and fetched resolution in Block 4 (`kizoven-api/app/blocks/clip_fetcher.py`), enforce honest `1080p` validation against `<1080p` sources and `720p` intermediates, and route inward trims within buffer bounds directly to `renderer` while routing outward trims or `720p`-to-`1080p` upgrades through `clip_fetcher` (`kizoven-api/app/orchestrator/runner.py`, `kizoven-api/app/api/routes.py`); verify with unit and route tests covering `<1080p` rejection, `720p`→`1080p` refetch routing, inward-trim reuse, and outward-trim refetch.

## 5. Renderer Audio Verification and Independent Per-Clip Publication

- [x] 5.1 Update `_has_audio_stream()` in `kizoven-api/app/blocks/renderer.py` to distinguish `ffprobe` execution/timeout/JSON errors (fail the clip) from verified silent media (`streams == []`); verify with unit tests asserting `ffprobe` errors fail clip rendering without emitting a muted MP4 while verified silent media renders cleanly.
- [x] 5.2 Refactor `Renderer.run()` in `kizoven-api/app/blocks/renderer.py` to stage, validate, atomically promote, and publish each rendered clip independently into `06_render_manifest.json` (clearing stale posters on non-fatal poster failure); verify with tests proving an earlier valid clip stays published in `06_render_manifest.json` when a later clip fails.

## 6. Persistent Draft Quick-Fix Overrides, Revision Concurrency, and Word Parity

- [x] 6.1 Add `revision_id` tracking and draft clip upsert/locking in `kizoven-api/app/storage/db.py`, update `PATCH /api/jobs/{job_id}/clips/{clip_id}` and `GET /api/jobs/{job_id}/clips/{clip_id}/editor` in `kizoven-api/app/api/routes.py` to persist draft overrides for unrendered plan clips, enforce `expected_head_revision_id` (`HTTP 409 Conflict`), and use the shared word-boundary intersection helper across editor and Block 6 renderer; verify with API and renderer tests covering draft persistence, unrestricted valid trim bounds (no ±3s cap), `409` stale revision conflicts, and boundary-crossing word parity.

## 7. Integration Verification and Documentation Alignment

- [x] 7.1 Run the full `kizoven-api` test suite against the disposable PostgreSQL test database and confirm all new and existing tests pass with zero regressions.
- [x] 7.2 Confirm `docs/static/DECISIONS.md` (`D-013`), `docs/living/ARCHITECTURE.md`, and `docs/temporary/research/production-architecture-rethink.md` match implemented behavior and run `openspec validate reconstruct-6block-core --strict` to verify zero errors or warnings.

## Workflow follow-up

- Review and verify implementation against `reconstruct-6block-core` specs via `openspec-verify-change` once implementation tasks complete.
- Archive `reconstruct-6block-core` via OpenSpec CLI and create a local Git commit once verified.
