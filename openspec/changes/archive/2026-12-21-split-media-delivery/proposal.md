# Proposal

## Why

The backend currently serves clip media through a single authenticated artifact route (`GET /api/jobs/{job_id}/artifacts/{artifact_name}`) that issues HTTP `307` redirects to expiring R2 URLs paired with credentialed requests (`crossOrigin="use-credentials"`). Splitting playback streaming from attachment downloads via short-lived, self-authenticating grants with verified `HTTP 206 Range` support enables smooth seeking/scrubbing, automatic grant renewal before expiry, and clean subtitle-free raw video playback for the Quick-Fix editor across both local and Cloudflare R2 storage backends.

## What Changes

- Add authenticated, owner-scoped media grant endpoints in `kizoven-api`:
  - `POST /api/jobs/{job_id}/clips/{clip_id}/playback-grant`: Issues a short-lived, cookie-free playback grant (`url`, `expires_at`, `expires_in_sec`, `renew_after_sec`, `variant`, `content_type`, `supports_range`, `cross_origin: "anonymous"`) targeting either the rendered clip (`variant="rendered"`), the clean subtitle-free raw clip (`variant="clean"`, `clips_raw/<clip_id>.mp4`) for Quick-Fix editing, or the clip poster (`variant="poster"`).
  - `POST /api/jobs/{job_id}/clips/{clip_id}/download-grant`: Issues a short-lived attachment download grant (`url`, `filename`, `expires_at`, `expires_in_sec`, `content_type`, `disposition: "attachment"`) with a sanitized, header-safe filename derived from the clip title and ID.
- Extend `R2StorageAdapter.get_presigned_download_url` to accept optional `response_content_disposition` and `response_content_type` parameters so R2 playback grants serve `inline` directly (no `307` redirect or credentialed CORS conflict) and download grants enforce `attachment; filename="..."`.
- Add a self-authenticating HMAC-signed local media endpoint (`GET` / `HEAD /api/media/stream/{token}`) that serves local media without cookies, enforces job existence and strict path confinement, sets `Accept-Ranges: bytes` and `Content-Disposition` (`inline` vs `attachment`), and implements verified `HTTP 206 Partial Content` / `HTTP 416 Range Not Satisfiable` byte-range streaming.
- Expose `clean_video_available` on `GET /api/jobs/{job_id}/clips/{clip_id}/editor` so clients know whether clean subtitle-free editing playback is ready.
- Keep `GET /api/jobs/{job_id}/artifacts/{artifact_name}` backward-compatible for JSON artifacts and existing callers.

## Capabilities

### New Capabilities

- `split-media-delivery`: Separate owner-authorized playback grants (cookie-free, `crossOrigin="anonymous"`, `HTTP 206 Range`, auto-renewal metadata, rendered vs. clean raw clip variants) and attachment download grants across local and object storage backends.

### Modified Capabilities

- None.

## Impact

- Affected backend modules in `kizoven-api/`:
  - `app/config.py` (`media_playback_grant_ttl_sec`, `media_download_grant_ttl_sec`, `media_grant_secret`)
  - `app/storage/adapter.py` (`R2StorageAdapter.get_presigned_download_url` disposition/content-type params)
  - `app/api/media_grants.py` (new focused helper for HMAC token signing/verification, safe filename sanitization, and HTTP `206` byte-range streaming)
  - `app/api/routes.py` (`POST /api/jobs/{job_id}/clips/{clip_id}/playback-grant`, `POST /api/jobs/{job_id}/clips/{clip_id}/download-grant`, `GET`/`HEAD /api/media/stream/{token}`, `clean_video_available` on editor response)
  - `tests/test_media_delivery.py` (new comprehensive unit and integration suite covering playback vs. download grants, clean vs. rendered variants, `HTTP 206`/`416` range streaming, tampered/expired/deleted-job token rejection, R2 presigned params, and owner isolation)
- Documentation updates in `docs/living/ARCHITECTURE.md`.
- No frontend UI changes (`kizoven-app` / `kizoven-web`), no new infrastructure dependencies, and `#6` Playable Draft Preview remains parked per founder decision (`2026-12-21`).
