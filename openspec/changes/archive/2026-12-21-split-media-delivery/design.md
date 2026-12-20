# Design

## Context

See `proposal.md` for motivation and scope. `GET /api/jobs/{job_id}/artifacts/{artifact_name}` currently requires session cookies and returns `307` redirects to R2 presigned URLs. For HTML5 `<video>` playback with `crossOrigin="anonymous"`, reliable seeking (`HTTP 206 Range`), automatic URL renewal before expiration, and clean subtitle-free editing (`clips_raw/<clip_id>.mp4`), playback and download delivery must be issued through explicit short-lived grants rather than cookie-coupled redirects.

## Goals / Non-Goals

**Goals:**
- Issue separate authenticated, owner-scoped playback grants (`inline`, `crossOrigin="anonymous"`, `HTTP 206 Range`, `renew_after_sec`) and download grants (`attachment; filename="..."`) for rendered clips, clean raw clips, and posters.
- Deliver uniform behavior across both `local` and `r2` storage backends (`D-007`) without adding any external service.
- Ensure deleted jobs immediately invalidate local signed stream URLs and that `attempts/` or path escapes can never be signed or served.
- Preserve existing `GET /api/jobs/{job_id}/artifacts/{artifact_name}` behavior for JSON artifacts and existing tests.

**Non-Goals:**
- Playable draft preview slicing for unrendered clips (`#6`, explicitly parked by founder on `2026-12-21` until founder self-testing).
- Frontend player or editor UI edits (`kizoven-app`).
- HLS/DASH segmented streaming (short MP4 clips use native HTML5 `<video>` with HTTP `206 Range`).

## Decisions

### 1. Explicit Grant Endpoints (`playback-grant` & `download-grant`) Returning JSON Metadata
- **Decision:** Add:
  - `POST /api/jobs/{job_id}/clips/{clip_id}/playback-grant` (accepting optional JSON body or query param `variant: Literal["rendered", "clean", "poster"] = "rendered"`).
  - `POST /api/jobs/{job_id}/clips/{clip_id}/download-grant` (accepting optional JSON body or query param `variant: Literal["rendered", "clean"] = "rendered"`).
  - Both enforce authenticated owner session via `locked_job(job_id, user_id=current_user.user_id)` + `session_is_current(...)`, resolve the target relative artifact path (`job_clips.video_key` / `output/<clip_id>.mp4` for `rendered`, `clips_raw/<clip_id>.mp4` for `clean`, `job_clips.poster_key` for `poster`), verify target existence, and return grant JSON including `url`, `expires_at`, `expires_in_sec`, `renew_after_sec` (for playback: `max(1, int(ttl * 0.75))`), `content_type`, and `disposition`/`cross_origin`.
- **Rationale:** Returning JSON grant metadata lets the frontend set `<video src={grant.url} crossOrigin="anonymous">` directly on R2 (zero `307` redirect) and schedule silent renewal at `renew_after_sec` without interrupting playback.
- **Alternatives Considered:** Query-flagging `GET /artifacts/...` with `307` redirects (breaks `crossOrigin="anonymous"` / credentialed redirects on R2 and hides expiration metadata needed for auto-renewal).

### 2. R2 Direct Presigned URLs with `ResponseContentDisposition` & `ResponseContentType`
- **Decision:** Extend `R2StorageAdapter.get_presigned_download_url(job_id, rel_path, expires_sec=3600, *, response_content_disposition=None, response_content_type=None)` to include `ResponseContentDisposition` (`inline` for playback, `attachment; filename="..."` for download) and `ResponseContentType` in `generate_presigned_url("get_object", Params=...)`.
- **Rationale:** Cloudflare R2 natively supports HTTP `206 Range` requests and `ResponseContentDisposition` on presigned S3v4 URLs without routing video bytes through `kizoven-api`.

### 3. Self-Authenticating Local Signed Stream Endpoint (`/api/media/stream/{token}`)
- **Decision:** Add `kizoven-api/app/api/media_grants.py` using stdlib `hmac` + `hashlib.sha256` + `base64.urlsafe_b64encode` (no new dependencies) to sign compact JSON claims `{j: job_id, p: clean_rel, d: "inline"|"attachment", f: safe_filename, c: content_type, exp: unix_ts}` using `Settings.media_grant_secret` (when non-empty; otherwise an ephemeral per-process `secrets.token_bytes(32)` generated at app creation so no hardcoded fallback secret exists).
- Serve `GET` and `HEAD /api/media/stream/{token}` without requiring cookies:
  - Verify constant-time HMAC signature (`hmac.compare_digest`), check `exp > now`, validate `job_id` and `clean_rel` (reject `attempts/` or escapes), and check `repo.get_job(job_id) is not None` so deleted jobs stop serving immediately.
  - Parse `Range: bytes=<start>-<end>` / `bytes=<start>-` / `bytes=-<suffix>` deterministically:
    - No `Range` header -> `200 OK` with `Accept-Ranges: bytes`, `Content-Length`, `Content-Type`, `Content-Disposition`.
    - Valid single byte range -> `206 Partial Content` streaming only the exact slice with `Content-Range: bytes <start>-<end>/<size>` and `Content-Length: <end - start + 1>`.
    - Invalid/out-of-bounds range -> `416 Range Not Satisfiable` with `Content-Range: bytes */<size>`.
  - Include `Cache-Control: private, no-store` and `Access-Control-Allow-Origin: *` (or matching allowed origin without credentials) so `<video crossOrigin="anonymous">` works identically in local dev and R2.
- **Rationale:** Zero new dependencies, zero hardcoded fallback secret, strict parity between local storage and R2, and guaranteed `HTTP 206` support across all test clients and browsers.

### 4. Configurable Grant TTLs & Editor Clean-Media Hint
- **Decision:** Add `media_playback_grant_ttl_sec: PositiveInt = 900`, `media_download_grant_ttl_sec: PositiveInt = 300`, and `media_grant_secret: str = ""` to `Settings`. Expose `clean_video_available: bool` (`runner.storage.exists(job_id, f"clips_raw/{clip_id}.mp4")`) in `GET /api/jobs/{job_id}/clips/{clip_id}/editor`.

## Risks / Trade-offs

- **Multi-process local deployments sharing signed URLs:** If `EMBEDDED_WORKER=false` runs multiple API instances in `local` storage mode without setting `MEDIA_GRANT_SECRET`, each API process generates its own ephemeral secret. → *Mitigation:* Document `MEDIA_GRANT_SECRET` for multi-instance local deployments (while single-instance local dev works out of the box with a fresh random secret, and R2 mode uses S3v4 presigned URLs directly).
- **Revoked user session vs. already-issued short-lived playback grant:** An already-issued self-authenticating grant remains valid until its short TTL (`expires_in_sec`) unless the job itself is deleted. → *Mitigation:* Keep grant TTLs short (default 15m playback / 5m download), require live session validation on every grant issuance and renewal, and check job existence on every local stream request.
