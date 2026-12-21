# resumable-chunked-uploads Specification

## Purpose

Provide resumable multi-part chunked upload sessions for local and R2 storage with isolated staging, integrity verification, atomic promotion to immutable job uploads, and Engine 1 readiness gating.

## Requirements

### Requirement: Owner-Scoped Resumable Upload Session Initialization and Inspection

`POST /api/jobs/{job_id}/uploads` SHALL create a PostgreSQL-backed upload session for an authenticated user's `created` `uploaded_media` job without imposing unapproved total file-size caps, computing `total_parts` from `total_size_bytes` and `chunk_size_bytes` (up to S3's 10,000-part limit). `GET /api/jobs/{job_id}/uploads/{upload_id}` MUST return current session status, recorded `uploaded_parts`, and `missing_parts` so clients can resume after disconnects.

#### Scenario: Initializing and inspecting a resumable upload session
- **WHEN** an authenticated owner calls `POST /api/jobs/{job_id}/uploads` with a valid `filename`, `total_size_bytes`, and `chunk_size_bytes` on a `created` `uploaded_media` job, and later calls `GET /api/jobs/{job_id}/uploads/{upload_id}`
- **THEN** the API returns `201 Created` with `upload_id`, `backend`, `chunk_size_bytes`, `total_parts`, `status: "uploading"`, and `GET` lists every missing part number

#### Scenario: Non-owned, non-uploaded_media, started, or already-sealed jobs are rejected
- **WHEN** a caller initializes a session for another user's job (`404`), a `youtube_url` job (`400`), an invalid filename (`400`), or a job that already started processing or already has a sealed upload (`409`)
- **THEN** the API rejects the request with the corresponding status code without creating a session

### Requirement: Isolated Chunk Staging and Idempotent Part Retries

Each upload session SHALL stage parts under an isolated per-session staging path (`uploads/.staging/<upload_id>/`) excluded from artifact listings and downloads. Local part PUT and R2 presigned part URL + acknowledgement endpoints MUST support out-of-order and idempotent part retries while the session status is `"uploading"`.

#### Scenario: Retrying and resuming local chunks out of order
- **WHEN** a client uploads part 2, retries part 2 after a simulated drop, inspects `GET /uploads/{upload_id}` to see `[1]` in `missing_parts`, and then uploads part 1
- **THEN** both chunks are persisted under `uploads/.staging/<upload_id>/`, retrying part 2 succeeds idempotently, and `uploads/.staging/` is excluded from `storage.list_files()` and artifact downloads

#### Scenario: Wrong part number or chunk size mismatch is rejected
- **WHEN** a client uploads a part outside `1..total_parts` or sends a local chunk whose byte length does not match the expected length for that part
- **THEN** the API rejects the request with `400 Bad Request` without corrupting staged parts

#### Scenario: R2 multipart part URL and acknowledgement flow
- **WHEN** `STORAGE_BACKEND=r2` and an owner requests a part URL via `POST /api/jobs/{job_id}/uploads/{upload_id}/parts/{part_number}/url` and acknowledges the uploaded ETag via `POST /api/jobs/{job_id}/uploads/{upload_id}/parts/{part_number}/ack`
- **THEN** the API issues a presigned `upload_part` URL bound to the session's `r2_multipart_upload_id`, tracks the put-grant expiry, and persists the part ETag for resume inspection

### Requirement: Staging-to-Immutable Verification, Sealing, and Idempotent Completion

`POST /api/jobs/{job_id}/uploads/{upload_id}/complete` MUST verify all parts, exact byte size, and optional SHA-256 before atomically promoting staged bytes to immutable `uploads/<filename>`, removing staging, and sealing the session. Repeating `complete` on a sealed session MUST return the same receipt, while further writes or aborts MUST return `409 Conflict`.

#### Scenario: Completing a verified local multi-part upload seals and promotes atomically
- **WHEN** all parts of a local session are uploaded and the owner calls `POST /api/jobs/{job_id}/uploads/{upload_id}/complete` with a matching `sha256`
- **THEN** the API promotes the assembled bytes atomically to `jobs/<job_id>/uploads/<filename>`, deletes `uploads/.staging/<upload_id>/`, updates the job's `source_uri` to `uploads/<filename>`, returns `status: "sealed"` with `verified_size_bytes` and `verified_sha256`, and repeating `complete` returns the same sealed receipt

#### Scenario: Checksum mismatch or missing parts fail loudly without promoting
- **WHEN** the owner calls `complete` with missing parts (`400`) or an `expected_sha256` / size mismatch (`400`)
- **THEN** the API rejects completion without creating or overwriting `uploads/<filename>` and leaves the session unsealed

#### Scenario: Completing a verified R2 multipart upload copies to immutable key and removes staging
- **WHEN** `STORAGE_BACKEND=r2` and all parts with ETags are provided or acknowledged before calling `complete`
- **THEN** the API calls `complete_multipart_upload`, verifies object `ContentLength == expected_size_bytes` via `head_object`, copies the staging object to `temp/jobs/<job_id>/uploads/<filename>`, deletes the staging object, and marks the session `sealed`

### Requirement: Engine 1 Readiness Gate, Session Abort, and Cleanup

Engine 1 execution (`enqueue`, `run_all`, `run/ingestor`) MUST reject starting an `uploaded_media` job with `409 Conflict` while it has an active `"uploading"` session and no `"sealed"` upload. `DELETE /api/jobs/{job_id}/uploads/{upload_id}` SHALL abort an `"uploading"` session (cleaning local staging or calling S3 `abort_multipart_upload`), and deleting a job MUST clean up any staged upload files or active R2 multipart uploads.

#### Scenario: Unsealed upload blocks Engine 1 until completed or aborted
- **WHEN** an `uploaded_media` job has an `"uploading"` resumable session and the owner calls `POST /api/jobs/{job_id}/enqueue`
- **THEN** the API rejects the request with `409 Conflict` until the session is completed (`sealed`) or aborted

#### Scenario: Aborting an in-progress session cleans staging and allows a fresh session
- **WHEN** an owner calls `DELETE /api/jobs/{job_id}/uploads/{upload_id}` on an `"uploading"` session
- **THEN** staging files are removed (or R2 multipart upload is aborted), the session transitions to `"aborted"`, and the owner may initialize a new upload session on the `created` job

#### Scenario: Legacy single-shot upload remains backward-compatible
- **WHEN** an `uploaded_media` job has no resumable upload session and a client uses legacy `POST /api/jobs/{job_id}/upload-url` or `PUT /api/jobs/{job_id}/upload-local`
- **THEN** single-shot upload and subsequent Engine 1 execution continue to succeed unchanged
