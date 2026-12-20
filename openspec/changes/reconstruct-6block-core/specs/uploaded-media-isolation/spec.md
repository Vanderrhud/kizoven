# Spec Delta

## ADDED Requirements

### Requirement: Local Upload Anti-Collision on Job Creation

`POST /api/jobs` MUST NOT deduplicate `uploaded_media` jobs against an existing active job solely because both requests share the same raw filename or canonical `uploads/<filename>` URI; each local upload submission MUST create a distinct job record with its own isolated `jobs/<job_id>/uploads/` namespace.

#### Scenario: Two local uploads with identical filename create separate jobs

- **WHEN** an authenticated user submits `POST /api/jobs` with `source_type="uploaded_media"` and `source_uri="video.mp4"` while another active `uploaded_media` job for the same user already uses `uploads/video.mp4`
- **THEN** the API creates and returns a new distinct `job_id` rather than reusing the earlier job

#### Scenario: External URL active deduplication remains intact

- **WHEN** an authenticated user submits `POST /api/jobs` twice within the deduplication window for the same normalized `youtube_url` or `external_url`
- **THEN** URL deduplication continues to apply independently of `uploaded_media` isolation
