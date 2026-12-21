# Proposal: Resumable Chunked Uploads & Staging-to-Immutable Verification

## Why

Local and R2 uploads currently rely on single-shot HTTP PUT requests (`PUT /api/jobs/{job_id}/upload-local` and `POST /api/jobs/{job_id}/upload-url`). If a creator's network drops midway through uploading a long video, the entire transfer fails and must restart from byte zero, and there is no staging-to-immutable verification gate ensuring all bytes arrived intact before Engine 1 starts processing.

## What Changes

- Add PostgreSQL-backed resumable chunked upload sessions (`upload_sessions`) supporting both local disk staging and Cloudflare R2 S3 multipart uploads without introducing arbitrary file-size caps (compliant with `D-013`).
- Add owner-scoped upload session endpoints for `created` `uploaded_media` jobs:
  - `POST /api/jobs/{job_id}/uploads` (initialize session with `filename`, `total_size_bytes`, optional `chunk_size_bytes`, optional `sha256`)
  - `GET /api/jobs/{job_id}/uploads/{upload_id}` (inspect progress and `missing_parts` for resume after reconnect)
  - `POST /api/jobs/{job_id}/uploads/{upload_id}/parts/{part_number}/url` (issue part upload target or presigned R2 `upload_part` URL)
  - `PUT /api/jobs/{job_id}/uploads/{upload_id}/parts/{part_number}` (idempotent local chunk upload into isolated `uploads/.staging/<upload_id>/`)
  - `POST /api/jobs/{job_id}/uploads/{upload_id}/parts/{part_number}/ack` (record completed R2 part ETag/size for cross-refresh resume)
  - `POST /api/jobs/{job_id}/uploads/{upload_id}/complete` (verify completeness, total byte size, and optional SHA-256, atomically promote staged object to immutable `uploads/<filename>`, clean staging, and seal the session)
  - `DELETE /api/jobs/{job_id}/uploads/{upload_id}` (abort in-progress upload session and clean local staging or abort R2 multipart upload)
- Enforce staging-to-immutable integrity: hide `uploads/.staging/` from artifact listings and downloads, reject Engine 1 execution (`enqueue` / `run_all` / `run/ingestor`) while an unsealed upload session is still `uploading`, reject mutations after a session is `sealed` (making `complete` idempotent), and abort/clean active staging on job deletion.
- Preserve backward compatibility with existing single-shot `POST /api/jobs/{job_id}/upload-url` and `PUT /api/jobs/{job_id}/upload-local` endpoints for jobs without a sealed resumable upload.

## Capabilities

### New Capabilities
- `resumable-chunked-uploads`: Multi-part resumable upload sessions for local and R2 storage with staging-to-immutable verification and Engine 1 readiness gating.

### Modified Capabilities
<!-- Existing uploaded-media-isolation requirements remain intact; new resumable sessions operate strictly within the existing per-job uploads/ namespace. -->

## Impact

- Workspace & Storage: `kizoven-api/app/contracts/workspace.py`, `kizoven-api/app/storage/adapter.py`, `kizoven-api/app/storage/db.py`.
- Runner & API: `kizoven-api/app/orchestrator/runner.py`, `kizoven-api/app/api/routes.py`, `kizoven-api/app/contracts/schemas.py`.
- Tests: `kizoven-api/tests/test_resumable_uploads.py`.
- Documentation: `docs/living/ARCHITECTURE.md`.
