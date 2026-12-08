# Tasks

## 1. Upload Namespace in JobWorkspace & Storage Adapters

- [x] 1.1 Add `validate_upload_filename`, `extract_upload_filename`, `JobWorkspace.uploads_dir`, and `JobWorkspace.resolve_upload_path` (updating `JobWorkspace.ensure_dirs()` to create `uploads/`) in `kizoven-api/app/contracts/workspace.py`, and add unit tests verifying valid filenames resolve under `jobs/<job_id>/uploads/` while traversals, path separators, NUL bytes, host paths, URL schemes, cross-job keys, and symlink escapes raise `InvalidArtifactPathError`.
- [x] 1.2 Update `is_temp_artifact`, `LocalStorageAdapter.get_presigned_upload_url`, and `R2StorageAdapter.get_presigned_upload_url` in `kizoven-api/app/storage/adapter.py` so upload URLs validate filenames, target `uploads/<safe_name>` / `temp/jobs/<job_id>/uploads/<safe_name>`, return relative `source_uri`, and verify with updated/new tests in `kizoven-api/tests/test_storage_adapter.py`.

## 2. API Route Validation & Upload Endpoint Isolation

- [x] 2.1 Validate and canonicalize `uploaded_media` `source_uri` values in `POST /api/jobs` (`kizoven-api/app/api/routes.py`) to `uploads/<safe_name>` (returning `HTTP 400` on invalid/host/traversal/URL URIs), and guard `POST /api/jobs/{job_id}/upload-url` and `PUT /api/jobs/{job_id}/upload-local` to require `source_type == "uploaded_media"`, validate filenames (`HTTP 400`), write exclusively into `ws.resolve_upload_path(safe_name)`, and return relative `source_uri`.
- [x] 2.2 Update existing `uploaded_media` fixtures in `kizoven-api/tests/test_api.py` (to use `PUT /upload-local` / `uploads/`) and add API tests proving path traversal/host path rejection (`HTTP 400`), non-`uploaded_media` upload rejection (`HTTP 400`), and non-overwrite when uploading `01_meta.json` or `03_clips_plan.json` via `PUT /upload-local`.

## 3. Block & Sandbox Worker Upload Containment

- [x] 3.1 Confine `LiveIngestorAdapter._resolve_uploaded_path` (`kizoven-api/app/blocks/ingestor.py`) and `LiveClipFetcherAdapter._resolve_media_input` (`kizoven-api/app/blocks/clip_fetcher.py`) strictly to `ctx.workspace.resolve_upload_path(extract_upload_filename(..., expected_job_id=ctx.job_id))`, removing host-path and unvalidated URL fallbacks.
- [x] 3.2 Update `_pull_missing_prerequisites` and `execute_block_task` in `kizoven-api/app/compute/sandbox_worker.py` to pull `uploaded_media` from `temp/jobs/<job_id>/uploads/<safe_name>` (with job-scoped fallback to `temp/jobs/<job_id>/<safe_name>`), write into `workspace.resolve_upload_path(safe_name)`, and exclude `uploads/<safe_name>` from dirty artifact upload sync.
- [x] 3.3 Update and add unit tests in `kizoven-api/tests/test_ingestor.py` and `kizoven-api/tests/test_clip_fetcher.py` (plus worker sync coverage) verifying valid `uploads/` media succeeds while existing host files, `http://127.0.0.1/...`, and cross-job `temp/jobs/<other_job>/...` URIs are rejected.

## 4. Caption HTTP Redirect Anti-SSRF Guard

- [x] 4.1 Update `_default_http_get` and `LiveIngestorAdapter._try_fetch_captions` in `kizoven-api/app/blocks/ingestor.py` to set `follow_redirects=False`, resolve relative `Location` headers, validate every hop against `validate_safe_external_url` with `dns_resolver`, enforce a max redirect hop limit (default `5`), and fail safely on missing `Location` headers.
- [x] 4.2 Add unit tests in `kizoven-api/tests/test_ingestor.py` verifying `302` redirects to `127.0.0.1` / `169.254.169.254` / internal hosts are blocked before contacting the target, >5 redirect hops abort cleanly, and valid public HTTPS redirects still return parsed `CoarseCaptionArtifact`.

## 5. Integration Verification

- [x] 5.1 Run the full `kizoven-api` pytest suite (`pytest`) and confirm all tests pass without regressions.

## Workflow follow-up

- Run `openspec verify harden-upload-and-caption-ssrf`, archive the change via `openspec archive harden-upload-and-caption-ssrf`, update `docs/temporary/INBOX.md` to clear `[P0-1]`, and commit locally (without pushing).
