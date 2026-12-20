# clip-export-workflow Specification

## Purpose

Decouples Source Analysis (Blocks 1–3) from independent Per-Clip Export jobs (Blocks 4–6) with immutable source analysis state, frozen clip revisions, per-clip export receipts, partial-failure isolation, and independent failed-clip retry.

## Requirements

### Requirement: Decoupled Source Analysis and Independent Per-Clip Export Fan-Out

Engine 1 (Blocks 1–3) MUST record `analysis_status` independently of clip exports and seed `job_clips` draft rows (`render_status = "draft"`) for every curated clip upon Block 3 completion, while Engine 2 (Blocks 4–6) MUST fan out confirmed Review Mode selections and Auto Mode exports into independent per-clip export queue items rather than one multi-clip batch queue item.

#### Scenario: Review Mode selection fans out into independent per-clip export jobs

- **WHEN** an owner submits `POST /api/jobs/{job_id}/select-clips` with `selected_clip_ids = ["clip_01", "clip_02"]` after analysis completes
- **THEN** the system creates a frozen `clip_revisions` snapshot and a `queued` `clip_exports` receipt for each selected clip and enqueues one independent per-clip export queue item per clip

#### Scenario: Auto Mode finishes analysis and fans out per-clip exports when funded

- **WHEN** a queued Auto Mode job finishes Block 3 (`curator`) and the owner's credit balance covers all planned clips
- **THEN** Engine 1 marks `analysis_status = "completed"`, seeds `job_clips`, atomically charges per-clip render fees, creates frozen `clip_revisions` and `clip_exports` receipts, and enqueues one independent per-clip export queue item per clip

### Requirement: Frozen Clip Revisions Protect In-Flight Exports from Concurrent Edits

Confirming a clip export or re-render MUST bind the export to an immutable `clip_revisions` snapshot of the clip's `ClipOverrides`, and concurrent `PATCH` edits while the export is in flight MUST advance `head_revision_id` without altering the in-flight export's inputs, exposing `head_revision_id`, `exported_revision_id`, and `has_unrendered_edits`.

#### Scenario: Concurrent edit during export advances head revision without affecting in-flight export

- **WHEN** `clip_01` starts exporting revision `R1` (`subtitle_preset = "viral_pop"`) and the owner commits a `PATCH` changing `subtitle_preset` to `"clean_karaoke"` (producing revision `R2`) while the export is still running
- **THEN** the in-flight export renders using frozen revision `R1`, records `exported_revision_id = R1` upon completion, preserves `R2` as `head_revision_id`, and reports `has_unrendered_edits = true`

#### Scenario: Completed export matching latest head revision reports no unrendered edits

- **WHEN** a clip finishes exporting its current `head_revision_id` with no newer edits committed
- **THEN** `exported_revision_id` equals `head_revision_id` and `has_unrendered_edits` is `false`

### Requirement: Per-Clip Export Receipts, Partial-Failure Isolation, and Independent Retry

Every clip export attempt MUST maintain a durable `clip_exports` receipt (`queued`, `exporting`, `exported`, `failed`, or `cancelled`) linked to its frozen `revision_id` and billing key; failure of one clip MUST NOT fail sibling clips or invalidate the parent project's succeeded clips, and the owner MUST be able to retry a failed clip independently.

#### Scenario: Partial failure preserves succeeded clips and exposes per-clip export summary

- **WHEN** a job exports `clip_01` and `clip_02` independently and `clip_01` succeeds while `clip_02` fails during rendering
- **THEN** `clip_01` keeps `render_status = "ready"` with an `exported` receipt and published MP4, `clip_02` records `render_status = "failed"` with a `failed` receipt and its charge refunded once, and the parent job settles with `analysis_status = "completed"` and an `export_summary` showing one exported and one failed clip

#### Scenario: Retrying a failed clip creates a new export receipt without affecting sibling clips

- **WHEN** the owner triggers a retry/re-render on failed `clip_02` (via `POST /api/jobs/{job_id}/clips/clip_02/rerender`) while `clip_01` is already `ready`
- **THEN** the system creates a new frozen revision binding and `clip_exports` receipt for `clip_02`, enqueues an independent per-clip export item, and leaves `clip_01`'s outputs and receipt untouched
