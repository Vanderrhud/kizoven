# Proposal

## Why

Even after separating the standalone worker process and durable SSE in Wave A1, primary Auto Mode and Review Mode exports still run Blocks 4–6 as one multi-clip batch job tied to a single parent job status and job-level lease. Splitting Source Analysis (Engine 1: Blocks 1–3) from independent Per-Clip Export jobs (Engine 2: Blocks 4–6) with immutable source analysis state, frozen clip revisions, and per-clip export receipts unlocks parallel clip exports, partial-failure isolation, safe editing while exports run, and graceful low-balance recovery without discarding curated drafts.

## What Changes

- Split Kizoven's six-block pipeline into two decoupled workflows on top of the existing blocks (`D-006`):
  - **Engine 1 (Source Analysis — Blocks 1–3):** Runs once per source video, seals source analysis state (`analysis_status` and immutable source metadata), and persists draft rows in `job_clips` (`render_status = "draft"`) for every curated clip.
  - **Engine 2 (Independent Per-Clip Export — Blocks 4–6):** Both Auto Mode handoff and Review Mode `POST /api/jobs/{job_id}/select-clips` fan out into independent per-clip export queue items (`export_clip:<clip_id>:<export_id>`), executing sibling clips in parallel up to configured worker capacity (`max_sandboxes`) while serializing concurrent exports of the same `(job_id, clip_id)`.
- Add PostgreSQL entity state tables and fields:
  - `clip_revisions`: Immutable frozen snapshots of `ClipOverrides` bound when an export is confirmed, so subsequent `PATCH` edits advance `head_revision_id` safely without mutating an in-flight export (exposing `head_revision_id`, `exported_revision_id`, and `has_unrendered_edits`).
  - `clip_exports`: Per-clip export receipts recording `export_id`, `job_id`, `clip_id`, frozen `revision_id`, `queue_id`, `status` (`queued`, `exporting`, `exported`, `failed`, `cancelled`), `output_resolution`, `start_block`, `billing_key`, `credits_charged`, output pointers, and error metadata.
  - Per-queue-item leases (`job_queue.lease_token`, `job_queue.lease_expires_at`) so parallel per-clip exports carry independent heartbeat-renewed leases and attempt-fenced artifact/manifest publication without blocking sibling clips.
- Preserve partial-failure isolation and independent retry: if one clip fails while sibling clips succeed, succeeded clips remain published with `exported` receipts, the failed clip's charge is refunded once, and the owner can retry that failed clip independently (charged once on retry since the prior failure was refunded).
- Make Auto Mode low-balance recovery graceful after analysis: if the owner's balance cannot cover rendering all planned clips after Engine 1 finishes, preserve curated drafts, charge zero render credits, retain the analysis charge, and pause cleanly at `awaiting_selection` with `auto_export_paused_reason = "insufficient_credits"` instead of marking the job dead/failed.
- Add optional lightweight `subtitle_style` settings inside `ClipOverrides` (`vertical_position_pct`, `text_color`, `highlight_color`, `font_size_scale`, `uppercase`, `words_per_caption`) honored by Block 6 (`renderer`) when set and defaulting to the active preset when omitted.

## Capabilities

### New Capabilities

- `clip-export-workflow`: Decoupled Source Analysis (Engine 1) vs. independent per-clip Export queue execution (Engine 2), frozen `clip_revisions`, per-clip `clip_exports` receipts, partial-failure isolation, and independent failed-clip retry.

### Modified Capabilities

- `credit-billing`: Graceful Auto Mode low-balance pause at `awaiting_selection` after analysis (preserving curated drafts with zero render charge) and single-charge billing semantics when retrying a previously refunded failed clip export.
- `draft-clip-revisions`: Optional lightweight `subtitle_style` overrides inside `ClipOverrides` wired into Block 6 rendering, plus non-disruptive head-revision editing while an older frozen revision exports.
- `job-runner-resilience`: Per-queue-item leases and per-`(job_id, clip_id)` serialization for independent per-clip exports so sibling clips of the same job can run in parallel up to configured capacity while job-wide analysis stays serialized per `job_id`.

## Impact

- Affected backend modules in `kizoven-api/`:
  - `app/contracts/schemas.py` (`SubtitleStyleOverrides`, `ClipOverrides.subtitle_style`, export receipt/summary response shapes)
  - `app/blocks/renderer.py` (apply optional `subtitle_style` overrides to ASS styles/text safely)
  - `app/storage/db.py` (`clip_revisions`, `clip_exports`, `jobs.analysis_status`, `job_queue.lease_token`/`lease_expires_at`/`clip_id`/`export_id`, per-clip queue claiming/fencing, per-job manifest serialization lock, atomic fan-out & retry helpers)
  - `app/orchestrator/runner.py` (Engine 1 -> draft seeding -> Auto Mode fan-out or graceful `awaiting_selection` pause; Review Mode fan-out; per-clip export worker execution using frozen revision snapshots; partial-failure job summary & export receipt lifecycle)
  - `app/api/routes.py` (expose `analysis_status`, `export_summary`, `exports` receipts, `head_revision_id`/`exported_revision_id`/`has_unrendered_edits`, retry/export endpoint compatibility on `failed`/`draft`/`ready` clips, `subtitle_style` merge in `PATCH`)
  - `tests/` (unit and integration tests covering two-engine fan-out, parallel per-clip execution, frozen revisions during concurrent edits, partial-failure isolation & retry billing, Auto Mode low-balance pause, and `subtitle_style` rendering)
- Documentation updates in `docs/living/ARCHITECTURE.md` and `docs/temporary/research/production-architecture-rethink.md`.
- No unapproved product caps, no new infrastructure dependencies (`D-005`, `D-007`), and no frontend UI edits in this change.
