# Design

## Context

See [proposal.md](./proposal.md) for motivation and capability boundaries, and `D-013` in [DECISIONS.md](../../../docs/static/DECISIONS.md) for the active architectural baseline. Kizoven runs a FastAPI backend (`kizoven-api/`) coordinating six modular video processing blocks over PostgreSQL (`job_queue`, `jobs`, `job_blocks`, `job_clips`) and a pluggable local/R2 `StorageAdapter`.

Currently:
- `startup_recover()` fails all `running`/`claimed` jobs unconditionally on app startup, and queue/block completion updates write without checking active execution ownership.
- Credit preflight checks only a single analysis minute before ingestion even when source duration is already known.
- `Ingestor` selects an original non-dubbed audio format but does not seal it into `01_meta.json`, allowing `Clip Fetcher` to resolve generic `bestaudio`.
- `POST /api/jobs` deduplicates active jobs by `source_uri` for `uploaded_media` too, colliding distinct local files with the same filename.
- `Renderer` maps `ffprobe` errors to `False` (silent video-only export) and withholds manifest publication until every clip in a batch finishes.
- `Clip Fetcher` collapses `buffer_start_sec`/`buffer_end_sec` onto trimmed bounds and re-render routing can send `1080p` overrides directly to `renderer` on `720p` intermediates or `<1080p` sources.
- Storing full `JobConfig.model_dump()` populates `min_clips`/`max_clips` in `model_fields_set` on reload, bypassing proportional clip scaling in `Curator`.
- `PATCH /api/jobs/{job_id}/clips/{clip_id}` returns `200` without persisting plan-only draft clips, lacks revision concurrency checks, and `get_clip_editor` drops boundary-crossing words that `Renderer` intersects.

## Goals / Non-Goals

**Goals:**
- Provide lease-fenced PostgreSQL execution ownership (`lease_token`, `lease_expires_at`), background lease heartbeats, expiry-only crash recovery (preserving fail-and-refund settlement), and attempt-scoped artifact publication checks.
- Enforce full-duration credit preflight whenever source duration is known prior to analysis.
- Seal original audio track selection across Block 1 (`01_meta.json`) and Block 4 (`clip_fetcher`).
- Guarantee unique job isolation for local `uploaded_media` submissions sharing a filename.
- Make Block 6 audio stream probing fail-closed on probe errors and publish each rendered clip independently to `06_render_manifest.json`.
- Enforce honest `1080p` exports (never upscaling `720p` intermediates or `<1080p` sources) and enable inward-trim raw clip reuse within buffered bounds.
- Preserve duration-proportional clip scaling via `JobConfig.explicit_clip_range`.
- Persist draft Quick-Fix `PATCH` overrides in `job_clips` with `expected_head_revision_id` (`HTTP 409`) optimistic concurrency and shared editor/renderer word-boundary intersection logic.

**Non-Goals:**
- Introducing unapproved product caps rejected by `D-013` (strict `60m`/`1 GiB`/daily discovery caps, bounded Auto-Export `3 of 5`, Quick-Fix `±3s` per-edge trim cap, or hard `max_clips = 5` forcing).
- Implementing parked lifecycle or pricing policies (`72h` automatic deletion scheduler, `no_matches` zero-clip free outcomes, commercial rate changes, V1 feature-exclusion removals, or auto-retry on lease expiry).
- Changing the three-application monorepo layout, default `process_mode = "auto"`, or existing presets (`angle_preset`, `framing_mode`, `subtitle_preset`, `720p`/`1080p`).

## Decisions

### 1. PostgreSQL Lease Columns, Heartbeat Renewal, and Fenced Updates
- **Choice**: Add `lease_token` (opaque UUID string) and `lease_expires_at` (`TIMESTAMPTZ`) to `job_queue` (and active attempt tracking on `jobs` where needed). Claiming a queue item sets a fresh `lease_token` and `lease_expires_at = NOW() + lease_ttl`. A background heartbeat task tied to the execution attempt periodically renews `lease_expires_at` using `WHERE queue_id = %s AND lease_token = %s AND status = 'claimed'`. Terminal updates (`complete_queue_item`, block/job completion, and storage publication checks) verify `lease_token` still matches the active lease.
- **Recovery**: Both `startup_recover()` and `reconcile_stale_jobs()` query only rows where `lease_expires_at <= NOW()` (or legacy rows with null lease timestamps older than the stale threshold), transitioning expired executions to `failed` and settling idempotent credit refunds.
- **Attempt-Scoped Publication**: Artifacts are staged in attempt-scoped temporary directories (e.g., `.tmp_attempt_<lease_token>_...`) and promoted/synced to storage only after asserting lease ownership is still valid.
- **Alternatives Considered**: Distributed Redis locks (rejected to avoid a new stateful dependency outside PostgreSQL per `D-005`); unconditional startup reset (rejected because rolling restarts or secondary processes kill healthy jobs).

### 2. Full-Duration Credit Preflight Before Execution
- **Choice**: When `POST /api/jobs/{job_id}/enqueue` or run endpoints execute preflight, inspect known source duration (e.g., already-probed or persisted metadata in `01_meta.json` or stored job duration metadata when available). If positive duration is known, require `ceil(duration_sec / 60) * analysis_rate` credits; otherwise fall back to `1 * analysis_rate`. Actual billing still debits against server-measured `01_meta.json` duration before Block 2.
- **Alternatives Considered**: Always checking only 1 minute upfront (rejected because long videos fail post-ingest); introducing a separate reserve/capture ledger (rejected per `D-010` and `D-013`).

### 3. Audio Track Locking in `01_meta.json`
- **Choice**: Extend `MetaArtifact` with optional `selected_audio_format: str | None` and `selected_audio_language: str | None`. Block 1 (`Ingestor`) records the chosen original audio format selector and language during metadata extraction. Block 4 (`Clip Fetcher`) reads those fields when constructing its external stream selection, preferring the locked format/language over generic `bestaudio` and falling back only when absent or unavailable.
- **Alternatives Considered**: Re-running audio heuristics independently in Block 4 (rejected because it risks track drift across metadata refreshes or dubbing changes).

### 4. Local Upload Anti-Collision
- **Choice**: In `POST /api/jobs`, skip active-job `find_active_job_by_source` deduplication whenever `source_type == "uploaded_media"`, while keeping URL deduplication for `youtube_url` and `external_url`.
- **Alternatives Considered**: Hashing upload content before job creation (rejected because uploads happen after job creation via `/upload-url` or `/upload-local`).

### 5. Fail-Closed Audio Probing and Per-Clip Manifest Publication in Renderer
- **Choice**: Replace boolean `_has_audio_stream() -> False` on errors with explicit error propagation on non-zero `ffprobe` exit, timeout, or invalid JSON; return `False` only when `ffprobe` succeeds with valid JSON reporting zero audio streams. In `Renderer.run()`, render, validate, atomically promote (`os.replace`), and update `06_render_manifest.json` per clip (removing stale posters when poster extraction fails non-fatally) so earlier valid clips remain published if a later clip fails.
- **Alternatives Considered**: All-or-nothing batch manifest promotion (rejected because a single late failure discards earlier valid renders and wastes compute).

### 6. Honest `1080p` Guard and Inward-Trim Buffer Reuse
- **Choice**: Record fetched raw clip vertical resolution (`raw_height` or probe check) alongside true buffered window `[buffer_start_sec, buffer_end_sec]` in `04_clips_raw.json`. Reject `output_resolution="1080p"` when `01_meta.json` `source_height < 1080`. During `PATCH` and re-render block routing, require `clip_fetcher` if requested resolution exceeds the existing raw clip's resolution (e.g., `720p` -> `1080p`) or if effective trim spans extend outside `[buffer_start_sec, buffer_end_sec]`; skip `clip_fetcher` when trims stay strictly inward inside buffered bounds at sufficient resolution.
- **Alternatives Considered**: Allowing FFmpeg to upscale `720p` intermediates into `1080p` (rejected as dishonest quality); always re-fetching on any trim change (rejected as wasteful).

### 7. Explicit Clip Range Tracking in `JobConfig`
- **Choice**: Add `explicit_clip_range: bool = False` to `JobConfig` and set it automatically in the model validator when `min_clips` or `max_clips` is present in `model_fields_set` (unless `explicit_clip_range` was explicitly provided). Block 3 (`Curator`) checks `jcfg.explicit_clip_range` rather than `model_fields_set` after reloading from PostgreSQL JSONB.
- **Alternatives Considered**: Storing `model_dump(exclude_unset=True)` in PostgreSQL (rejected because downstream readers expect complete serialized config dicts and partial defaults complicate schema evolution).

### 8. Persistent Draft `job_clips`, Optimistic Revision Concurrency, and Word-Boundary Parity
- **Choice**: Upsert draft rows into `job_clips` (with a revision identifier column/token such as `revision_id` / `head_revision_id`) when `PATCH /api/jobs/{job_id}/clips/{clip_id}` targets an unrendered plan clip, preserving `render_status` cleanly for draft vs rendered clips. `ClipOverridesPatch` accepts optional `expected_head_revision_id`; when supplied and mismatched against the locked `job_clips` row (or initial draft revision), return `HTTP 409 Conflict`. Extract a shared pure helper in `app/contracts/schemas.py` for mapping global transcript words intersecting effective clip spans (including boundary-crossing words clamped into span bounds) and use it identically in `GET /api/jobs/{job_id}/clips/{clip_id}/editor` and Block 6 ASS generation.
- **Alternatives Considered**: Persisting draft overrides in JSON files outside PostgreSQL (rejected because concurrent `PATCH` updates and render summary writes need row-level ACID locking in PostgreSQL).

## Risks / Trade-offs

- **Lease TTL vs. Long Synchronous Subprocesses**: A heartbeat interval that is too slow or blocked on the event loop could let a healthy lease expire prematurely → Run heartbeat renewal on a dedicated lightweight timer/thread-safe loop with TTL significantly exceeding the renewal cadence, and verify lease validity before any publication step.
- **Per-Clip Manifest Writes on Storage Sync**: Publishing `06_render_manifest.json` per clip increases manifest writes during multi-clip renders → Write media files before the manifest and perform atomic `os.replace` locally so partial failures leave a consistent manifest pointing only to promoted clips.
- **Backward Compatibility for Legacy Jobs**: Older jobs in PostgreSQL or storage may lack `lease_token`, `selected_audio_format`, `explicit_clip_range`, or `head_revision_id` → Use additive nullable/defaulted columns and optional Pydantic fields so existing rows continue reading cleanly without destructive migrations.

## Migration Plan

1. Apply additive `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` statements inside `JobRepository._init_db()` for `job_queue` (`lease_token`, `lease_expires_at`) and `job_clips` (`head_revision_id` / revision token) with safe defaults.
2. Keep all new Pydantic fields (`explicit_clip_range`, `expected_head_revision_id`, `selected_audio_format`, `selected_audio_language`) optional/defaulted so existing JSON artifacts in local storage or R2 remain valid.
3. Rollback is safe at the code level because added columns are nullable/defaulted and do not alter existing data invariants.
