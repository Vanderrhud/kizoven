# uploaded-media-isolation Specification

## Purpose

Confines user-uploaded media inputs, upload endpoints, object storage keys, and processing block file lookups to a dedicated per-job `uploads/` namespace so clients cannot read arbitrary host/cross-job files or overwrite pipeline artifacts.

## Requirements

### Requirement: Validated single-file upload namespace in JobWorkspace

The per-job workspace SHALL provide a dedicated `uploads/` subdirectory (`jobs/<job_id>/uploads/`) and validate upload filenames as single safe filename components, rejecting empty strings, NUL bytes, path separators (`/` or `\`), `.` or `..` segments, and symlink escapes outside `uploads/`.

#### Scenario: Safe upload filename resolves strictly inside uploads namespace

- **WHEN** a job resolves an upload filename such as `podcast_ep1.mp4`
- **THEN** the resolved filesystem path lies strictly inside `jobs/<job_id>/uploads/podcast_ep1.mp4`

#### Scenario: Traversal, path separator, or symlink escape rejected

- **WHEN** a caller supplies `../01_meta.json`, `sub/file.mp4`, `.`, `..`, an empty string, a NUL byte, or a symlink pointing outside `jobs/<job_id>/uploads/`
- **THEN** upload path validation raises `InvalidArtifactPathError` and refuses to resolve the target

### Requirement: API validation and canonicalization for uploaded_media job creation

`POST /api/jobs` SHALL validate `source_uri` whenever `source_type` is `uploaded_media`, accepting only a plain safe filename, `uploads/<filename>`, or `temp/jobs/<job_id>/[uploads/]<filename>`, canonicalizing the persisted `source_uri` to `uploads/<filename>`, and rejecting invalid values with `HTTP 400`.

#### Scenario: Plain upload filename accepted and canonicalized on job creation

- **WHEN** a client requests `POST /api/jobs` with `source_type="uploaded_media"` and `source_uri="episode_terbaru.mp4"`
- **THEN** the API returns `HTTP 201` with `source_uri` canonicalized to `"uploads/episode_terbaru.mp4"`

#### Scenario: Host paths, traversals, and URL schemes rejected on job creation

- **WHEN** a client requests `POST /api/jobs` with `source_type="uploaded_media"` and `source_uri` set to an absolute path (such as `/etc/passwd` or `/tmp/video.mp4`), a home-relative path (`~/video.mp4`), a traversal path (`../other/a.mp4`), or a URL (`http://...`, `https://...`, `file://...`)
- **THEN** the API rejects the request with `HTTP 400` and does not create a job record

### Requirement: Isolated upload endpoints preventing pipeline artifact overwrite

`POST /api/jobs/{job_id}/upload-url` and `PUT /api/jobs/{job_id}/upload-local` SHALL permit uploads only for jobs with `source_type="uploaded_media"`, reject invalid or multi-segment filenames with `HTTP 400`, store local uploads exclusively inside `jobs/<job_id>/uploads/<safe_name>` (returning relative `source_uri: "uploads/<safe_name>"`), and issue object-storage presigned upload keys under `temp/jobs/<job_id>/uploads/<safe_name>`.

#### Scenario: Uploading a pipeline artifact filename does not overwrite job root artifacts

- **WHEN** an `uploaded_media` job already has `01_meta.json` or `03_clips_plan.json` in `jobs/<job_id>/` and a client uploads via `PUT /api/jobs/{job_id}/upload-local?filename=01_meta.json`
- **THEN** the uploaded payload is written to `jobs/<job_id>/uploads/01_meta.json`, the response `source_uri` is `"uploads/01_meta.json"`, and the root `01_meta.json` artifact remains intact

#### Scenario: Upload endpoints reject non-uploaded_media jobs and invalid filenames

- **WHEN** a client calls `POST /api/jobs/{job_id}/upload-url` or `PUT /api/jobs/{job_id}/upload-local` on a `youtube_url` job, or supplies `filename=../01_meta.json` or `filename=sub/file.mp4`
- **THEN** the API returns `HTTP 400` without issuing an upload target or writing to disk

#### Scenario: Object-storage upload URL targets isolated temp upload key

- **WHEN** R2 object storage generates a presigned upload URL for `(job_id, "podcast.mp4")`
- **THEN** the issued `object_key` and `source_uri` target `temp/jobs/<job_id>/uploads/podcast.mp4`

### Requirement: Workspace-confined uploaded media resolution in processing blocks

The ingestion and clip-fetching blocks SHALL resolve `uploaded_media` inputs strictly inside the active job's `uploads/` directory, rejecting arbitrary host filesystem paths, cross-job `temp/jobs/<other_job_id>/...` references, and unvalidated HTTP/HTTPS URLs.

#### Scenario: Processing blocks reject host paths, unvalidated URLs, and cross-job URIs

- **WHEN** the ingestion or clip-fetching block runs with `source_type="uploaded_media"` and `source_uri` pointing to an existing arbitrary host file, an `http://127.0.0.1/...` URL, or `temp/jobs/<other_job_id>/input.mp4` for a different `job_id`
- **THEN** execution fails immediately and refuses to read the external, network, or cross-job source

#### Scenario: In-workspace uploaded media ingests and fetches normally

- **WHEN** `jobs/<job_id>/uploads/input.mp4` exists and `source_uri` references `uploads/input.mp4` (or `temp/jobs/<job_id>/uploads/input.mp4`)
- **THEN** ingestion and clip fetching read from `jobs/<job_id>/uploads/input.mp4` and complete normally

### Requirement: Sandbox worker upload sync and legacy key fallback

When pulling `uploaded_media` from R2 object storage into a sandbox workspace, the worker SHALL read from `temp/jobs/<job_id>/uploads/<safe_name>` (with a job-scoped fallback to legacy `temp/jobs/<job_id>/<safe_name>`), stage the file under `uploads/<safe_name>`, and exclude `uploads/<safe_name>` from dirty artifact upload sync.

#### Scenario: Sandbox worker stages uploaded media into uploads directory and skips re-upload

- **WHEN** the sandbox worker executes `ingestor` or `clip_fetcher` for an `uploaded_media` job in R2 mode
- **THEN** it pulls the source video from `temp/jobs/<job_id>/uploads/<safe_name>` (or falls back to `temp/jobs/<job_id>/<safe_name>` for the same `job_id`) into `uploads/<safe_name>` and does not re-upload that source file during dirty artifact sync

### Requirement: Local Upload Anti-Collision on Job Creation

`POST /api/jobs` MUST NOT deduplicate `uploaded_media` jobs against an existing active job solely because both requests share the same raw filename or canonical `uploads/<filename>` URI; each local upload submission MUST create a distinct job record with its own isolated `jobs/<job_id>/uploads/` namespace.

#### Scenario: Two local uploads with identical filename create separate jobs

- **WHEN** an authenticated user submits `POST /api/jobs` with `source_type="uploaded_media"` and `source_uri="video.mp4"` while another active `uploaded_media` job for the same user already uses `uploads/video.mp4`
- **THEN** the API creates and returns a new distinct `job_id` rather than reusing the earlier job

#### Scenario: External URL active deduplication remains intact

- **WHEN** an authenticated user submits `POST /api/jobs` twice within the deduplication window for the same normalized `youtube_url` or `external_url`
- **THEN** URL deduplication continues to apply independently of `uploaded_media` isolation
