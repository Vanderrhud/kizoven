## Why

Three P0 security vulnerabilities were identified in `kizoven-api`:
1. `uploaded_media` `source_uri` values are not validated at job creation and allow reading arbitrary host filesystem paths or cross-job files inside `LiveIngestorAdapter._resolve_uploaded_path`, `LiveClipFetcherAdapter._resolve_media_input`, and `sandbox_worker`.
2. Local uploads via `PUT /api/jobs/{job_id}/upload-local` and `LocalStorageAdapter.get_presigned_upload_url` write directly into the job workspace root using client-supplied filenames, allowing an upload such as `01_meta.json` or `03_clips_plan.json` to overwrite generated pipeline artifacts.
3. Caption fetching in `LiveIngestorAdapter._try_fetch_captions` validates only the initial URL before calling `_default_http_get` with `follow_redirects=True`, allowing an attacker-controlled URL to bypass host-side anti-SSRF checks via HTTP `3xx` redirects to loopback, private, or link-local metadata endpoints.

## What Changes

- Introduce a dedicated per-job upload namespace (`uploads/<safe_filename>` locally and `temp/jobs/<job_id>/uploads/<safe_filename>` in object storage) managed by `JobWorkspace` (`kizoven-api/app/contracts/workspace.py`) and storage adapters (`kizoven-api/app/storage/adapter.py`).
- **BREAKING** Validate and canonicalize `uploaded_media` `source_uri` values in `POST /api/jobs` (`kizoven-api/app/api/routes.py`) to `uploads/<safe_filename>`, rejecting arbitrary host paths, traversals, and URL schemes with `HTTP 400`.
- Restrict `POST /api/jobs/{job_id}/upload-url` and `PUT /api/jobs/{job_id}/upload-local` to `uploaded_media` jobs with validated single-segment filenames, store local uploads strictly inside `jobs/<job_id>/uploads/<safe_filename>`, and return relative `source_uri` values instead of host paths.
- Confine `uploaded_media` input resolution in `LiveIngestorAdapter`, `LiveClipFetcherAdapter`, and `sandbox_worker` strictly to the active job's `uploads/` namespace (with a job-scoped legacy R2 key read fallback `temp/jobs/<job_id>/<safe_filename>` in `sandbox_worker`).
- Disable automatic HTTP redirect following in `_default_http_get` (`kizoven-api/app/blocks/ingestor.py`) and validate every redirect `Location` target hop-by-hop with `validate_safe_external_url` up to a bounded hop limit.

## Capabilities

### New Capabilities
- `uploaded-media-isolation`: Confines uploaded media filenames, upload endpoints, storage keys, and block/worker file resolution to an isolated per-job `uploads/` namespace.
- `caption-fetch-ssrf`: Enforces hop-by-hop anti-SSRF validation and bounded redirect hops when fetching external caption tracks.

### Modified Capabilities

## Impact

- **Backend code**: `kizoven-api/app/contracts/workspace.py`, `kizoven-api/app/storage/adapter.py`, `kizoven-api/app/api/routes.py`, `kizoven-api/app/blocks/ingestor.py`, `kizoven-api/app/blocks/clip_fetcher.py`, `kizoven-api/app/compute/sandbox_worker.py`.
- **Tests**: `kizoven-api/tests/test_api.py`, `kizoven-api/tests/test_ingestor.py`, `kizoven-api/tests/test_clip_fetcher.py`, `kizoven-api/tests/test_storage_adapter.py`.
- **Frontend (`kizoven-app`)**: No code changes required (`ClipperWorkbench.tsx` already sends plain `selectedFile.name`).
- **Out of scope**: Authentication/authorization, `P0-3`/`P1`/`P2` backlog items, and deferred frontend (`[UI / P0-2]`) work.
