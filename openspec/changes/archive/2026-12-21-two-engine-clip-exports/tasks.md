# Tasks

## 1. Subtitle Style Overrides Contract & Block 6 Rendering

- [x] 1.1 Add `SubtitleStyleOverrides` (`vertical_position_pct`, `text_color`, `highlight_color`, `font_size_scale`, `uppercase`, `words_per_caption`) and optional `subtitle_style` on `ClipOverrides` in `kizoven-api/app/contracts/schemas.py`, wire merge handling in `kizoven-api/app/api/routes.py`, and apply optional `subtitle_style` cleanly in `kizoven-api/app/blocks/renderer.py`; verify validation, preset-default preservation, and ASS output generation in `kizoven-api/tests/test_renderer.py`.

## 2. PostgreSQL Entity State Tables, Per-Clip Queue Leases & Manifest Locking

- [x] 2.1 Add `jobs.analysis_status`, `jobs.source_version`, `job_clips.exported_revision_id`, `clip_revisions`, `clip_exports`, and per-queue-item lease columns (`job_queue.lease_token`, `job_queue.lease_expires_at`, `job_queue.clip_id`, `job_queue.export_id` with pair CHECK and expiry index) in `kizoven-api/app/storage/db.py`, plus repository helpers for freezing revisions, creating/updating export receipts, per-job manifest lock context (`manifest_lock`), and per-queue-item lease claim/renew/verify/release/expiry recovery; verify parallel sibling clip claiming, same-clip serialization, job-wide serialization, and per-export expiry recovery in `kizoven-api/tests/test_db_queue.py`.

## 3. Two-Engine Runner Orchestration, Fan-Out, Frozen Revisions & Partial-Failure Isolation

- [x] 3.1 Update `kizoven-api/app/orchestrator/runner.py` so Engine 1 (Blocks 1–3) updates `analysis_status = "completed"` and seeds `job_clips` draft rows from `03_clips_plan.json`; in Auto Mode, fan out funded planned clips into independent per-clip export items (or pause cleanly at `awaiting_selection` with `auto_export_paused_reason = "insufficient_credits"` and zero render charge when underfunded); and in Review Mode `select-clips`, fan out selected clips into independent per-clip export items with frozen `clip_revisions` and `clip_exports` receipts; verify in `kizoven-api/tests/test_two_engine_exports.py` and `kizoven-api/tests/test_billing.py`.
- [x] 3.2 Execute per-clip export queue items (`export_clip:*` and `rerender_clip:*`) in `kizoven-api/app/orchestrator/runner.py` using the frozen `clip_revisions` snapshot, per-queue-item lease heartbeat, attempt-scoped staging, and per-job locked shared manifest merging (`04_clips_raw.json`, `04_crop_plan.json`, `06_render_manifest.json`), updating `clip_exports` receipts, settling/refunding only that clip's `billing_key`, preserving partial failures without failing sibling clips, and maintaining concurrent `PATCH` head-revision safety (`head_revision_id`, `exported_revision_id`, `has_unrendered_edits`); verify parallel multi-clip manifest integrity, concurrent edit isolation, partial failure, and failed-clip retry billing in `kizoven-api/tests/test_two_engine_exports.py`.

## 4. API Serialization, Retry Compatibility & Documentation

- [x] 4.1 Update `kizoven-api/app/api/routes.py` and `JobRunner.enrich_job` so job and clip editor payloads expose `analysis_status`, `export_summary`, per-clip `head_revision_id`, `exported_revision_id`, `has_unrendered_edits`, and `latest_export` / `exports` receipts, and allow `POST /api/jobs/{job_id}/clips/{clip_id}/rerender` on `ready`, `failed`, or `draft` clips once analysis is complete; verify in `kizoven-api/tests/test_two_engine_exports.py` and `kizoven-api/tests/test_api.py`.
- [x] 4.2 Update `docs/living/ARCHITECTURE.md` to reflect the decoupled Engine 1 / Engine 2 workflow, frozen `clip_revisions`, per-clip `clip_exports` receipts, and per-clip queue leases without recording metrics or test counts, and verify `openspec validate --all --strict` passes.
- [x] 4.3 Run targeted tests (`tests/test_two_engine_exports.py`, `tests/test_renderer.py`, `tests/test_db_queue.py`, `tests/test_billing.py`, `tests/test_api.py`) and then the full `kizoven-api` pytest suite (`env -u PROBE_TIMEOUT_SEC DATABASE_URL="postgresql://autoclipper:autoclipper@127.0.0.1:5432/autoclipper_test" STORAGE_BACKEND=local COMPUTE_BACKEND=local .venv/bin/python -m pytest -q --tb=short`) and confirm zero failures.

## Workflow follow-up

- Review `git diff` and verify against OpenSpec requirements before archiving `two-engine-clip-exports`.
- Archive the change, commit locally, and update `Kokpit Kizoven`.
