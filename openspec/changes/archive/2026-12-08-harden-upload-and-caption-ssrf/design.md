## Context

See [proposal.md](./proposal.md) for motivation and `docs/living/ARCHITECTURE.md` / `docs/static/DECISIONS.md` (`D-006`, `D-007`) for the macro six-block pipeline and provider-agnostic storage architecture.

Currently:
- `JobWorkspace` places all artifacts inside `jobs/<job_id>/`, with no dedicated namespace or single-filename validator for uploaded source media.
- `LocalStorageAdapter.get_presigned_upload_url` and `PUT /api/jobs/{job_id}/upload-local` resolve `Path(filename).name` straight into `jobs/<job_id>/<safe_name>`, returning `str(target)` (an absolute host path).
- `LiveIngestorAdapter._resolve_uploaded_path` and `LiveClipFetcherAdapter._resolve_media_input` allow arbitrary host filesystem paths (`Path(source_uri).is_file()`) and even HTTP URLs inside `clip_fetcher._resolve_media_input`.
- `_default_http_get` in `app/blocks/ingestor.py` sets `follow_redirects=True` on `httpx.Client`, bypassing the initial `validate_safe_external_url` check on `3xx` responses.

## Goals / Non-Goals

**Goals:**
- Confine every `uploaded_media` read and write strictly within `jobs/<job_id>/uploads/<safe_filename>` (and `temp/jobs/<job_id>/uploads/<safe_filename>` on R2) across API creation, upload endpoints, ingestion, clip fetching, and sandbox synchronization.
- Preserve existing browser upload UX in `kizoven-app` without requiring frontend edits (`ClipperWorkbench.tsx` already submits `selectedFile.name`).
- Validate every HTTP redirect hop on caption fetches with the active DNS resolver before issuing requests.

**Non-Goals:**
- Authentication/authorization and per-user ownership enforcement (tracked separately in `Parked`).
- Downstream refetch/rerender artifact staging (`P0-3`) and DB concurrency hardening (`P1-1`).

## Decisions

### 1. Centralized Upload Namespace Helpers in `app/contracts/workspace.py`
- Add `validate_upload_filename(filename: str) -> str`: enforces a single filename component (no empty string, whitespace-only, NUL `\x00`, `/` or `\`, `.` or `..`, or drive prefix `:` cleanly blocked) raising `InvalidArtifactPathError`. Unlike `Path(filename).name` (which silently strips directory traversal like `../../etc/passwd` -> `passwd` or `sub/file.mp4` -> `file.mp4` on routes), `validate_upload_filename` rejects malformed multi-segment names outright at API boundaries, while still cleanly accepting normal browser filenames like `my video.mp4`.
- Add `extract_upload_filename(source_uri: str, *, expected_job_id: str | None = None) -> str`:
  - Normalizes slashes and rejects empty values, `\x00`, URL schemes (`http://`, `https://`, `file://`, etc.), `~` home paths, Windows drive paths, leading `/` paths, and any `..` / `.` segments.
  - Accepts exactly:
    1. `<filename>` (single segment)
    2. `uploads/<filename>`
    3. `temp/jobs/<job_id>/<filename>` or `temp/jobs/<job_id>/uploads/<filename>` (only when `expected_job_id` is None or matches `<job_id>`).
  - Returns the validated `<filename>` via `validate_upload_filename`.
  - Raises `InvalidArtifactPathError` on anything else (including `/etc/passwd`, `/tmp/video.mp4`, or `temp/jobs/other_job/input.mp4`).
- Add `JobWorkspace.uploads_dir` (`self.job_dir / "uploads"`) and `JobWorkspace.resolve_upload_path(filename: str) -> Path`, which calls `validate_upload_filename`, resolves inside `self.uploads_dir`, checks `is_relative_to(self.uploads_dir.resolve())` (blocking symlinks escaping `uploads/`), and creates/targets `jobs/<job_id>/uploads/<filename>`. Update `JobWorkspace.ensure_dirs()` to also create `self.uploads_dir`.
- **Rationale / Alternatives**: Centralizing these helpers guarantees `routes.py`, `storage/adapter.py`, `ingestor.py`, `clip_fetcher.py`, and `sandbox_worker.py` enforce identical rules instead of duplicating ad-hoc `Path(...)` checks.

### 2. Storage & Upload Endpoints Alignment (`app/storage/adapter.py`, `app/api/routes.py`)
- Update `is_temp_artifact(rel_path)` in `app/storage/adapter.py` so `norm.startswith("uploads/")` is classified as a temporary artifact (matching `temp/jobs/<job_id>/uploads/<safe_name>`).
- Update `LocalStorageAdapter.get_presigned_upload_url`: validate `filename` with `validate_upload_filename`, build URL-encoded `upload_url` (`urllib.parse.quote(safe_name, safe="")`), `object_key = build_object_key(job_id, f"uploads/{safe_name}")`, and `source_uri = f"uploads/{safe_name}"` (no host path leakage).
- Update `R2StorageAdapter.get_presigned_upload_url`: validate `filename` with `validate_upload_filename`, and set `key = build_object_key(job_id, f"uploads/{safe_name}")` -> `temp/jobs/{job_id}/uploads/{safe_name}`.
- Update `POST /api/jobs` (`routes.py`): when `payload.source_type == "uploaded_media"`, call `extract_upload_filename(payload.source_uri)` (allowing canonicalization of legacy `temp/jobs/...` or `uploads/...` or plain filename inputs) and store `normalized_uri = f"uploads/{safe_name}"`. Raise `HTTP 400` on `InvalidArtifactPathError`.
- Update `POST /api/jobs/{job_id}/upload-url` and `PUT /api/jobs/{job_id}/upload-local`:
  - Fetch job and verify `job["source_type"] == "uploaded_media"`, otherwise raise `HTTP 400`.
  - Validate `filename` with `validate_upload_filename` (converting `InvalidArtifactPathError` to `HTTP 400`).
  - `upload_local_file` writes bytes strictly to `ws.resolve_upload_path(safe_name)` and returns `{"uploaded": True, "filename": safe_name, "source_uri": f"uploads/{safe_name}"}`.
  - Catch `InvalidJobIdError` / `InvalidArtifactPathError` cleanly as `HTTP 400`.
- **Alternative considered**: Storing a `uploaded_filename` DB column; rejected because canonicalizing `source_uri = "uploads/<safe_name>"` requires zero PostgreSQL schema migration and preserves compatibility with existing R2 temp key parsing.

### 3. Processing Block & Sandbox Worker Containment (`ingestor.py`, `clip_fetcher.py`, `sandbox_worker.py`)
- `LiveIngestorAdapter._resolve_uploaded_path(ctx)`: extract `safe_name = extract_upload_filename(ctx.source_uri, expected_job_id=ctx.job_id)`, resolve `ws_file = ctx.workspace.resolve_upload_path(safe_name)`, and raise `FileNotFoundError` if `not ws_file.is_file()` (or propagate `InvalidArtifactPathError` / fail loudly on unsafe URIs). Remove the fallback reading arbitrary `Path(ctx.source_uri).expanduser()` from the host filesystem.
- `LiveClipFetcherAdapter._resolve_media_input(ctx, source_uri)`: strictly validate and resolve via `extract_upload_filename(source_uri, expected_job_id=ctx.job_id)` + `ctx.workspace.resolve_upload_path(safe_name)` (removing arbitrary host `Path` and unvalidated `http://`/`https://` branches). (Note: `clip_fetcher` still treats `youtube_url` / `external_url` separately.)
- `sandbox_worker._pull_missing_prerequisites` and `execute_block_task`:
  - When `source_type == "uploaded_media"`, resolve `safe_name = extract_upload_filename(source_uri, expected_job_id=job_id)` and `dest = workspace.resolve_upload_path(safe_name)`.
  - For R2 pull on `ingestor` / `clip_fetcher`, try `f"temp/jobs/{job_id}/uploads/{safe_name}"` first, then job-scoped legacy fallback `f"temp/jobs/{job_id}/{safe_name}"` (never using an unvalidated `source_uri` key directly!).
  - In `skip_files`, exclude `f"uploads/{safe_name}"` so the uploaded source video is not re-synced back as a dirty block output.

### 4. Hop-by-Hop Caption Redirect SSRF Guard (`app/blocks/ingestor.py`)
- Refactor `_default_http_get(url: str, timeout: float, *, dns_resolver: DnsResolver = socket.getaddrinfo, max_redirects: int = 5, client_factory: Callable[..., Any] | None = None) -> str`:
  - Set `follow_redirects=False` on `httpx.Client` (preserving `transport=httpx.HTTPTransport(local_address="0.0.0.0")` unless `client_factory` is supplied for unit tests).
  - Re-validate `current_url = validate_safe_external_url(url, dns_resolver=dns_resolver)` before the first request.
  - Loop `for _ in range(max_redirects + 1)`: issue `client.get(current_url)`. If `resp.is_redirect` (or `300 <= resp.status_code < 400`), extract `Location` header; if missing, raise `ValueError`; resolve `next_url = urljoin(current_url, location)` and validate `current_url = validate_safe_external_url(next_url, dns_resolver=dns_resolver)`. If loop finishes without a non-redirect response, raise `ValueError("Too many caption redirects")`. Otherwise call `resp.raise_for_status()` and return `resp.text`.
- In `LiveIngestorAdapter._try_fetch_captions`: if `self.http_get is _default_http_get`, invoke `_default_http_get(url, timeout, dns_resolver=self.dns_resolver)`; otherwise call `self.http_get(url, timeout)` so custom 2-arg `HttpGetter` test fakes continue working seamlessly.

## Risks / Trade-offs

- **Existing tests relying on raw `/tmp/...` `source_uri` -> Mitigation:** Update `tests/test_api.py` and `tests/test_ingestor.py` / `tests/test_clip_fetcher.py` / `tests/test_storage_adapter.py` fixtures so uploaded media is placed in `ws.resolve_upload_path(...)` (or uploaded via `PUT /upload-local`) while adding negative security tests asserting `/tmp/...` and traversal paths fail.
- **Pre-existing R2 jobs whose `source_uri` was `temp/jobs/<job_id>/<filename>` -> Mitigation:** `extract_upload_filename` accepts `temp/jobs/<job_id>/<filename>` only when `<job_id>` matches `ctx.job_id`, and `sandbox_worker` checks `temp/jobs/<job_id>/uploads/<filename>` first with fallback to `temp/jobs/<job_id>/<filename>`.
- **Note on pre-existing bug (`parse_json3_captions` outside `try/except`) -> Boundary:** Kept out of scope for `P0-1` (tracked in `[P2-1]`) so this diff stays focused on security hardening.
