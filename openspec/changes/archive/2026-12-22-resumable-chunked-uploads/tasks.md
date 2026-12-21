# Tasks: Resumable Chunked Uploads & Staging-to-Immutable Verification

## 1. Workspace Staging Namespace & Storage Primitives

- [x] 1.1 Extend `kizoven-api/app/contracts/workspace.py` with isolated `upload_staging_dir(upload_id)` / `resolve_upload_part_path(upload_id, part_number)` helpers under `uploads/.staging/<upload_id>/` (symlink-safe, validated via `validate_attempt_token`), and exclude `uploads/.staging/` from `JobWorkspace.list_artifacts()`; verify unit tests confirm staging isolation and traversal rejection.
- [x] 1.2 Extend `kizoven-api/app/storage/adapter.py` and `kizoven-api/app/config.py` with streaming local chunk assembly + SHA-256 verification + atomic promotion, R2 multipart upload methods (`create_multipart_upload`, `get_presigned_upload_part_url`, `complete_multipart_upload`, `abort_multipart_upload`, `verify_and_promote_upload`), `uploads/.staging/` exclusion in `list_files()`, multipart abort cleanup in `delete_job_storage()`, and `r2_min_part_size_bytes` setting; verify local and mock-R2 storage tests pass.

## 2. PostgreSQL Upload Session State Machine & Engine 1 Gate

- [x] 2.1 Add `upload_sessions` table, index, and repository methods (`create_upload_session`, `get_upload_session`, `record_upload_part`, `seal_upload_session`, `abort_upload_session`, `has_unsealed_upload_session`, `has_sealed_upload_session`) in `kizoven-api/app/storage/db.py`, updating `jobs.source_uri` and `jobs.upload_fingerprint` atomically on seal; verify PostgreSQL repository tests pass.
- [x] 2.2 Wire the Engine 1 readiness gate in `kizoven-api/app/orchestrator/runner.py` (`enqueue`, `run_all`, `run_block("ingestor")`) to raise `JobStateConflictError` when an `uploaded_media` job has an unsealed `"uploading"` session without a sealed upload; verify Engine 1 blocks unsealed jobs and runs normally once sealed or when using legacy single-shot uploads.

## 3. Resumable Upload HTTP API, Schemas, Tests & Docs

- [x] 3.1 Add request/response schemas in `kizoven-api/app/contracts/schemas.py` and implement owner-scoped resumable upload endpoints in `kizoven-api/app/api/routes.py` (`POST /jobs/{job_id}/uploads`, `GET /jobs/{job_id}/uploads/{upload_id}`, `POST /jobs/{job_id}/uploads/{upload_id}/parts/{part_number}/url`, `PUT /jobs/{job_id}/uploads/{upload_id}/parts/{part_number}`, `POST /jobs/{job_id}/uploads/{upload_id}/parts/{part_number}/ack`, `POST /jobs/{job_id}/uploads/{upload_id}/complete`, `DELETE /jobs/{job_id}/uploads/{upload_id}`), block `uploads/.staging/` in artifact routes, and guard legacy single-shot upload routes against sealed/active resumable sessions; verify `kizoven-api/tests/test_resumable_uploads.py` passes for both local and mock-R2 flows.
- [x] 3.2 Document the resumable chunked upload and staging-to-immutable flow in `docs/living/ARCHITECTURE.md` and verify consistency with implemented routes.

## 4. Verification

- [x] 4.1 Run `kizoven-api/tests/test_resumable_uploads.py`, affected upload/API/account tests, the full `kizoven-api` pytest suite against `autoclipper_test`, and `openspec validate --all --strict`, confirming zero failures.

## Workflow follow-up

- Archive the change via `openspec archive` after verification passes and commit locally on `feat/reconstruct-6block-core`.
