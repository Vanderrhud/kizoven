# Design: Resumable Chunked Uploads & Staging-to-Immutable Verification

## Context

`uploaded_media` jobs currently upload via single-shot `PUT /api/jobs/{job_id}/upload-local` (local disk) or `POST /api/jobs/{job_id}/upload-url` (R2 presigned `put_object`). Both write directly to `uploads/<filename>` without chunking, resume tracking, or a staging-to-immutable verification barrier. See `proposal.md` for motivation and `openspec/specs/uploaded-media-isolation/spec.md` for namespace isolation constraints.

## Goals / Non-Goals

**Goals:**
- Support resumable multi-part uploads on both `local` and `r2` storage backends using one unified PostgreSQL state machine (`upload_sessions`).
- Enforce staging-to-immutable promotion: Engine 1 never reads partial/unverified staged uploads, and `uploads/.staging/` is invisible to artifact listings and media routes.
- Comply strictly with `D-013` (no arbitrary total file-size cap; only S3's technical 10,000-part maximum and valid positive chunk sizes).
- Keep legacy single-shot upload routes (`upload-url`, `upload-local`) backward-compatible for existing callers and tests.

**Non-Goals:**
- Adding frontend upload UI changes in `kizoven-app` (deferred to UI overhaul).
- Implementing TUS protocol headers (standard REST JSON + binary chunk PUT keeps browser/fetch integration thin and works directly with R2 presigned `upload_part` URLs).

## Decisions

1. **PostgreSQL `upload_sessions` Table (`db.py`)**
   - Stores `upload_id` (PK), `job_id` (FK -> `jobs(job_id) ON DELETE CASCADE`), `user_id`, `filename`, `backend` (`local`/`r2`), `staging_key`, `target_source_uri`, `r2_multipart_upload_id`, `expected_size_bytes`, `expected_sha256`, `chunk_size_bytes`, `total_parts`, `uploaded_parts` (JSONB dict keyed by string part number), `status` (`uploading` | `sealed` | `aborted`), `verified_size_bytes`, `verified_sha256`, `sealed_at`, `created_at`, `updated_at`.
   - Indexed on `(job_id, status)`.
   - Only one active (`uploading`) session per job at a time (or a new init while a `sealed` session exists fails with `409 Conflict`). If an `uploading` session already exists and a caller tries to start a second session without aborting the first, reject with `409 Conflict` to avoid orphaned staging bytes.

2. **Chunk Sizing Rules (No Arbitrary Total File Cap)**
   - Default `chunk_size_bytes = 8 * 1024 * 1024` (8 MiB).
   - `total_size_bytes >= 1`, `chunk_size_bytes >= 1`, `total_parts = ceil(total_size_bytes / chunk_size_bytes) <= 10_000`.
   - In R2 mode, when `total_parts > 1`, non-final parts must satisfy S3/R2's minimum part size unless overridden by `Settings.r2_min_part_size_bytes` (default `5 * 1024 * 1024`, configurable in tests to allow small fake-S3 multipart tests without allocating 5 MiB buffers!). Wait — making `r2_min_part_size_bytes` a clean setting (default `5 * 1024 * 1024`) gives real production R2 safety AND super-fast unit tests!
   - Expected byte size for part `p` (`1 <= p <= total_parts`):
     - If `p < total_parts`: `chunk_size_bytes`
     - If `p == total_parts`: `total_size_bytes - (total_parts - 1) * chunk_size_bytes`

3. **Isolated Staging & Atomic Promotion**
   - **Local backend**:
     - `JobWorkspace.upload_staging_dir(upload_id)` resolves strictly inside `jobs/<job_id>/uploads/.staging/<upload_id>/` using `validate_attempt_token(upload_id)` and symlink/containment checks.
     - Each chunk writes to a temp file in that staging dir and atomically `os.replace`s to `part_<05d>.bin`.
     - `complete` reads parts `1..total_parts` sequentially into a temp file in `uploads/`, computing cumulative byte count and SHA-256 on the fly (streaming in 1 MiB buffers so large videos never load fully into RAM!). If count != `expected_size_bytes` or `expected_sha256` mismatches, unlinks temp file and raises `400`. Otherwise atomically `os.replace(tmp, uploads/<safe_name>)` and removes `uploads/.staging/<upload_id>/`.
     - `JobWorkspace.list_artifacts()` and `LocalStorageAdapter.list_files()` exclude `uploads/.staging/` (just like `attempts/`), and `routes.py` artifact serving rejects `uploads/.staging/` paths.
   - **R2 backend**:
     - `R2StorageAdapter` adds clean multipart primitives:
       - `create_multipart_upload(job_id, staging_rel, content_type=...) -> str` (returns S3 `UploadId`)
       - `get_presigned_upload_part_url(job_id, staging_rel, upload_id, part_number, expires_sec=3600) -> str`
       - `complete_multipart_upload(job_id, staging_rel, upload_id, parts) -> dict`
       - `abort_multipart_upload(job_id, staging_rel, upload_id) -> None`
       - `verify_and_promote_upload(job_id, staging_rel, target_rel, expected_size_bytes) -> int` (`head_object` size verification -> `copy_object` to `temp/jobs/<job_id>/uploads/<safe_name>` -> `delete_object` staging key; updates `_artifact_cache`).
     - `R2StorageAdapter.list_files()` excludes `uploads/.staging/` prefixes.
     - `R2StorageAdapter.delete_job_storage()` aborts any in-progress multipart uploads for `temp/jobs/<job_id>/` (via `list_multipart_uploads` if supported by the S3 client, plus explicit abort of any tracked `r2_multipart_upload_id`) in addition to deleting objects.

4. **Engine 1 Readiness Gate & Job Mutation Fencing**
   - `JobRunner.enqueue`, `JobRunner.run_all`, and `JobRunner.run_block("ingestor")` check via `repo.has_unsealed_upload_session(job_id)`: if an `uploaded_media` job has any `upload_sessions` row with `status = 'uploading'` (and no `sealed` row), raise `JobStateConflictError` (`409 Conflict`).
   - Legacy `POST /upload-url` and `PUT /upload-local` also reject with `409 Conflict` if the job already has a `sealed` upload session (or an active `uploading` session).
   - All upload session mutations run under `runner.repo.locked_job` / `runner.job_activity` with `session_is_current` verification so account erasure and concurrent job transitions remain race-free.

## Risks / Trade-offs

- **Streaming local assembly I/O**: Assembling chunks copies staged bytes once on `complete` before deleting staging. Streaming in 1 MiB chunks keeps memory O(1) even for multi-gigabyte uploads, and `os.replace` guarantees Engine 1 never observes a half-written file.
- **R2 checksum verification**: S3/R2 `head_object` reliably returns exact `ContentLength` and `ETag`, whereas full-object SHA-256 is not automatically computed by S3 unless supplied per part. In R2 mode, `complete` verifies all part ETags + `head_object` exact `ContentLength == expected_size_bytes` (and verifies `expected_sha256` if `verified_sha256` / metadata checksum is supplied by the client or storage).
