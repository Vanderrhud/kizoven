# Design

## Context

See `proposal.md` for motivation and scope. Wave A1 (`2026-12-21-separate-worker-and-durable-sse`) established the standalone worker process (`python -m app.worker`), `EMBEDDED_WORKER=false` control-plane isolation, and PostgreSQL durable `job_events` + `LISTEN/NOTIFY` SSE. However, primary Auto Mode and Review Mode exports still execute Blocks 4–6 as a single job-wide batch item serialized by one `jobs.lease_token`.

Wave A2 completes the **Two-Engine Core** (`#1` + `#2`) on top of the existing six modular blocks (`D-006`) and PostgreSQL database (`D-005`), implementing every founder-approved behavior without introducing any unapproved product caps (`D-013`).

## Goals / Non-Goals

**Goals:**
- Separate Engine 1 (Source Analysis: Blocks 1–3, tracking `jobs.analysis_status` and seeding `job_clips` drafts) from Engine 2 (Independent Per-Clip Export: Blocks 4–6, one queue item per clip).
- Introduce immutable frozen `clip_revisions` snapshots and per-clip `clip_exports` receipts in PostgreSQL.
- Support parallel execution of distinct sibling clips of the same job up to `max_sandboxes` via per-queue-item leases (`job_queue.lease_token`, `job_queue.lease_expires_at`) and per-`(job_id, clip_id)` serialization, while serializing shared manifest merges (`04_clips_raw.json`, `04_crop_plan.json`, `06_render_manifest.json`) per `job_id`.
- Preserve partial-failure isolation, independent failed-clip retry (charged once after prior failure refund), and graceful Auto Mode low-balance pause at `awaiting_selection` with curated drafts intact.
- Add optional lightweight `subtitle_style` overrides inside `ClipOverrides` and wire them cleanly into Block 6 (`renderer.py`).

**Non-Goals:**
- Playable draft preview video slicing or split HTTP `206 Range` playback grants (Wave B).
- Multi-tool folder refactoring (`platform/*` vs `tools/clipper`, deferred by founder until adding a second tool).
- Frontend UI changes (`kizoven-app` / `kizoven-web`).
- Changing commercial credit rates or adding auto-retry on lease expiry (parked per `D-013`).

## Decisions

### 1. Per-Queue-Item Leases + Per-`(job_id, clip_id)` Serialization for Engine 2
- **Decision:** Add `lease_token UUID`, `lease_expires_at TIMESTAMPTZ`, `clip_id TEXT`, and `export_id TEXT` columns to `job_queue` (with a pair CHECK constraint and partial expiry index).
  - **Job-wide items** (`clip_id IS NULL`: `run_all`, `run_block:*`, `resume_from_clip_fetcher`): acquire both `job_queue.lease_token` and `jobs.lease_token`, and require no other `claimed` item for that `job_id`.
  - **Per-clip export items** (`clip_id IS NOT NULL`: `export_clip:<clip_id>:<start_block>` or `rerender_clip:<clip_id>:<start_block>`): acquire a per-queue-item `job_queue.lease_token` (leaving `jobs.lease_token` free for sibling clips), require no `claimed` job-wide item on `job_id`, and require no other `claimed` per-clip item on the same `(job_id, clip_id)`.
  - Heartbeat renewal, lease verification, attempt-scoped staging (`attempts/<lease_token>/...`), and expiry-only crash recovery (`recover_orphaned_jobs` / `reconcile_stale_jobs`) operate cleanly on both `jobs.lease_token` (job-wide) and `job_queue.lease_token` (per-clip).
- **Rationale:** Allows `clip_01` and `clip_02` of the same job to export concurrently up to `max_sandboxes` while preventing concurrent writes to the same clip and preserving exact job-level fencing for Engine 1.
- **Alternatives Considered:** Keeping one `jobs.lease_token` per job (blocks sibling clips from running in parallel and couples all clip lifecycles to one batch lease).

### 2. Concurrency-Safe Shared Manifest Merging Across Parallel Clip Exports
- **Decision:** When a per-clip export merges its output entry into shared workspace/storage manifests (`04_clips_raw.json`, `04_crop_plan.json`, `06_render_manifest.json`), acquire a short-lived PostgreSQL per-job lock (e.g., `pg_advisory_xact_lock(hashtext(job_id))` or `SELECT job_id FROM jobs WHERE job_id = %s FOR UPDATE`) around the read-from-storage → merge-target-clip → write-and-publish step, fenced on the export's active `lease_token`. Each clip still stages its own `.mp4`/`.ass`/`.jpg` under `attempts/<lease_token>/` (and `clips_raw/.tmp_*` / `output/.tmp_*`) outside the lock, so heavy FFmpeg/network work remains 100% parallel!
- **Rationale:** Eliminates lost updates when two sibling clips finish Blocks 4, 5, or 6 at the same instant without serializing compute.

### 3. Entity State Tables (`clip_revisions`, `clip_exports`, `jobs.analysis_status`)
- **Decision:**
  - Add `jobs.analysis_status TEXT NOT NULL DEFAULT 'pending'` (`pending` | `running` | `completed` | `failed` | `cancelled`) plus `jobs.source_version INTEGER NOT NULL DEFAULT 1` (incremented/sealed when Block 1 completes).
  - Add `clip_revisions (revision_id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE, clip_id TEXT NOT NULL, overrides JSONB NOT NULL DEFAULT '{}'::jsonb, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())` with index `(job_id, clip_id, created_at DESC)`.
  - Add `clip_exports (export_id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE, clip_id TEXT NOT NULL, revision_id TEXT NOT NULL REFERENCES clip_revisions(revision_id), queue_id TEXT REFERENCES job_queue(queue_id) ON DELETE SET NULL, status TEXT NOT NULL, output_resolution TEXT NOT NULL, start_block TEXT NOT NULL, billing_key TEXT, credits_charged INTEGER NOT NULL DEFAULT 0, video_key TEXT, subtitle_key TEXT, poster_key TEXT, file_size_bytes BIGINT, duration_sec DOUBLE PRECISION, error_message TEXT, error_code TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), started_at TIMESTAMPTZ, completed_at TIMESTAMPTZ, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())` with index `(job_id, clip_id, created_at DESC)`.
  - Add `job_clips.exported_revision_id TEXT` (updated when an export succeeds). `enrich_job` and clip editor responses expose `head_revision_id` (alias matching `revision_id`), `exported_revision_id`, `has_unrendered_edits` (`bool(exported_revision_id and revision_id != exported_revision_id)`), per-clip `latest_export` / `exports` summary, `analysis_status`, and `export_summary` (`{total, draft, queued, exporting, exported, failed, cancelled}`).
- **Rationale:** Clean separation of Source Analysis, Draft Head Revision, Frozen Export Revision, and Export Receipt without breaking existing `job_clips` fields read by `kizoven-app` or existing tests.

### 4. Unified Engine 2 Fan-Out for Auto Mode, Review Mode, and Retry/Re-render
- **Decision:**
  - After Block 3 (`curator`) completes:
    - Always seed missing `job_clips` draft rows (`render_status = 'draft'`) from `03_clips_plan.json` (preserving any pre-existing draft overrides if present) and mark `analysis_status = 'completed'`.
    - In **Review Mode**: set `jobs.status = 'awaiting_selection'`.
    - In **Auto Mode**:
      - Determine planned clips (`plan.clips[:limit]` using existing proportional/config logic, no unapproved caps).
      - Attempt atomic render charge for all planned clips.
      - **If `InsufficientCreditsError`**: roll back render charge (0 render credits charged), keep analysis charge settled, preserve all curated draft rows in `job_clips`, store `telemetry["auto_export_paused_reason"] = "insufficient_credits"`, and transition `jobs.status = 'awaiting_selection'` (without failing the job!).
      - **If funded**: freeze a `clip_revisions` snapshot and insert a `clip_exports` receipt per clip.
        - In **queued/async execution** (`enqueue` / worker): enqueue one independent `export_clip:<clip_id>:clip_fetcher` queue item per clip (carrying `export_id`, `clip_id`, `render_resolution`, `billing_key`), keep `jobs.status = 'running'` while any clip export is `queued`/`exporting`, and settle `jobs.status = 'completed'` once all clip exports reach a terminal state (with `export_summary` accurately reporting any partial failures).
        - In **synchronous `POST /api/jobs/{job_id}/run-all`** (and `select-clips?async_mode=false`): execute the per-clip exports sequentially/synchronously in-request using the same frozen-revision + export-receipt execution path so synchronous callers receive the completed result directly while maintaining 100% schema/receipt parity!
  - `POST /api/jobs/{job_id}/select-clips` (with `async_mode=True`) uses the exact same atomic charge + freeze revision + create receipts + enqueue independent `export_clip` items flow.
  - `POST /api/jobs/{job_id}/clips/{clip_id}/rerender` accepts clips in `ready`, `failed`, or `draft` state (whenever `analysis_status == 'completed'` or `jobs.status in ('completed', 'awaiting_selection')`), charges 1x render fee (fair on retry because prior failure was refunded), freezes the current/merged `ClipOverrides` into `clip_revisions`, creates a new `clip_exports` receipt, and enqueues an independent per-clip export item (`rerender_clip:<clip_id>:<start_block>` linked to `export_id`).

### 5. Lightweight `SubtitleStyleOverrides` in `ClipOverrides` and `renderer.py`
- **Decision:** Add `SubtitleStyleOverrides(BaseModel)` to `schemas.py` with optional fields:
  - `vertical_position_pct: float | None = Field(default=None, ge=5.0, le=90.0)` (distance from bottom in % of `play_res_y`, overriding `margin_v`)
  - `text_color: str | None = None` (`#RRGGBB`, validated via regex, converted to ASS `&H00BBGGRR` SecondaryColour)
  - `highlight_color: str | None = None` (`#RRGGBB`, validated via regex, converted to ASS `&H00BBGGRR` PrimaryColour)
  - `font_size_scale: float | None = Field(default=None, ge=0.6, le=1.6)`
  - `uppercase: bool | None = None`
  - `words_per_caption: int | None = Field(default=None, ge=1, le=8)`
  Add `subtitle_style: SubtitleStyleOverrides | None = None` to `ClipOverrides`, merge it in `_merge_clip_overrides`, and apply it in `generate_ass_subtitles` / `_build_ass_style_line` in `renderer.py` (with zero behavioral change when `subtitle_style is None`).

## Risks / Trade-offs

- **Existing tests expecting Auto Mode low-balance to return 402/failed:** `test_auto_402_keeps_analysis_and_starts_no_render` in `tests/test_billing.py` previously asserted `failed` + `402`. → *Mitigation:* Explicitly updated in both `credit-billing` delta spec and `tasks.md` to assert the founder-approved graceful pause (`awaiting_selection`, preserved drafts, zero render charge, `insufficient_credits` code/reason).
- **Parallel manifest contention on `04_clips_raw.json` / `06_render_manifest.json`:** Concurrent clips updating the same JSON file could drop sibling entries. → *Mitigation:* Per-job PostgreSQL lock around manifest read-merge-write plus attempt-scoped per-lease staging paths, covered directly by a parallel multi-clip integration test.
- **Orphaned per-clip export recovery:** A worker crash during one per-clip export must expire and refund only that clip's `job_queue` lease and `clip_exports` receipt without touching sibling clips or parent analysis. → *Mitigation:* `recover_orphaned_jobs` and `reconcile_stale_jobs` inspect expired `job_queue.lease_expires_at` independently per export, mark only that receipt/clip `failed`, and refund only that export's `billing_key`.
