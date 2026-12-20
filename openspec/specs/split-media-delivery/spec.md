# split-media-delivery Specification

## Purpose

Separates short-lived, cookie-free media playback grants with verified HTTP 206 byte-range streaming and auto-renewal metadata from attachment download grants across local and object storage backends.

## Requirements

### Requirement: Owner-Authorized Playback Grants with Renewal Metadata and Clean Edit Variant

`POST /api/jobs/{job_id}/clips/{clip_id}/playback-grant` MUST require an active authenticated owner session and return a short-lived, cookie-free playback grant (`url`, `expires_at`, `expires_in_sec`, `renew_after_sec`, `variant`, `content_type`, `supports_range`, `cross_origin`) supporting `variant="rendered"` (published clip MP4), `variant="clean"` (subtitle-free `clips_raw/<clip_id>.mp4` for editing), and `variant="poster"`.

#### Scenario: Owner receives a cookie-free playback grant for rendered and clean raw clip variants

- **WHEN** an authenticated job owner calls `POST /api/jobs/{job_id}/clips/{clip_id}/playback-grant` with `variant="rendered"` or `variant="clean"` and the target media exists
- **THEN** the API responds `200 OK` with a self-authenticating `url`, `expires_at`, `expires_in_sec`, `renew_after_sec` strictly shorter than `expires_in_sec`, `supports_range = true`, and `cross_origin = "anonymous"`

#### Scenario: Missing clean raw clip or unauthorized caller is rejected

- **WHEN** an unauthenticated user or non-owner calls `playback-grant`, or the owner requests `variant="clean"` when `clips_raw/<clip_id>.mp4` does not exist
- **THEN** unauthorized callers receive `401` or `404` without exposing a URL, and a missing target asset returns `404`

### Requirement: Separate Attachment Download Grants with Sanitized Filenames

`POST /api/jobs/{job_id}/clips/{clip_id}/download-grant` MUST require an active authenticated owner session and issue a short-lived attachment download grant (`url`, `filename`, `expires_at`, `expires_in_sec`, `content_type`, `disposition = "attachment"`) whose response enforces `Content-Disposition: attachment` with a sanitized, header-safe filename rather than inline playback.

#### Scenario: Download grant enforces attachment disposition and safe filename

- **WHEN** an authenticated owner requests `POST /api/jobs/{job_id}/clips/{clip_id}/download-grant` for a rendered clip whose title contains quotes, slashes, or control characters
- **THEN** the API returns a download grant with a sanitized `.mp4` `filename`, `disposition = "attachment"`, and a URL whose response (local or R2 presigned params) sets `Content-Disposition: attachment; filename="..."`

### Requirement: Self-Authenticating Local Media Streaming with Verified HTTP 206 Byte Ranges

`GET` and `HEAD /api/media/stream/{token}` MUST validate the signed grant token without requiring session cookies, verify the job still exists and the artifact stays strictly inside the job namespace (blocking `attempts/` and traversal), serve `Accept-Ranges: bytes`, support `HTTP 206 Partial Content` and `HTTP 416 Range Not Satisfiable`, and reject tampered, expired, or deleted-job tokens.

#### Scenario: Signed playback URL serves HTTP 206 byte ranges without cookies

- **WHEN** a client sends `GET /api/media/stream/{token}` with `Range: bytes=0-15` and no session cookie using a valid playback grant token
- **THEN** the server responds `206 Partial Content` with `Accept-Ranges: bytes`, `Content-Range: bytes 0-15/<total>`, `Content-Length: 16`, `Content-Disposition: inline`, and the exact requested 16 bytes

#### Scenario: Out-of-bounds byte range returns HTTP 416 and invalid or deleted-job tokens fail

- **WHEN** a client requests an unsatisfiable `Range` header on a valid stream URL, or presents an expired, tampered, or deleted-job grant token
- **THEN** unsatisfiable ranges return `416 Range Not Satisfiable` with `Content-Range: bytes */<total>`, while expired/tampered tokens return `401`/`403` and deleted-job tokens return `404`
