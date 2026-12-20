# Tasks

## 1. Settings, R2 Presigned Disposition & Signed Local Media Helper

- [x] 1.1 Add `media_playback_grant_ttl_sec: PositiveInt = 900`, `media_download_grant_ttl_sec: PositiveInt = 300`, and `media_grant_secret: str = ""` to `kizoven-api/app/config.py`, and extend `R2StorageAdapter.get_presigned_download_url` in `kizoven-api/app/storage/adapter.py` with optional `response_content_disposition` and `response_content_type` parameters; verify unit coverage in `kizoven-api/tests/test_media_delivery.py`.
- [x] 1.2 Create `kizoven-api/app/api/media_grants.py` implementing constant-time HMAC-SHA256 grant token signing/verification (with per-app random ephemeral secret when `MEDIA_GRANT_SECRET` is unset, never a hardcoded fallback secret), safe filename sanitization for `Content-Disposition`, and verified `HTTP 200` / `206 Partial Content` / `416 Range Not Satisfiable` byte-range parsing and streaming; verify unit coverage in `kizoven-api/tests/test_media_delivery.py`.

## 2. Playback Grant, Download Grant & Anonymous Local Stream Endpoints

- [x] 2.1 Add authenticated owner-scoped `POST /api/jobs/{job_id}/clips/{clip_id}/playback-grant` (`variant`: `rendered` | `clean` | `poster`) and `POST /api/jobs/{job_id}/clips/{clip_id}/download-grant` (`variant`: `rendered` | `clean`), add cookie-free `GET` and `HEAD /api/media/stream/{token}` enforcing job existence and path confinement (blocking `attempts/` and escapes), and expose `clean_video_available` on `GET /api/jobs/{job_id}/clips/{clip_id}/editor` in `kizoven-api/app/api/routes.py` (and wire per-app ephemeral grant key on `app.state` in `kizoven-api/app/main.py` if needed); verify owner isolation, rendered/clean/poster grants, R2 presigned params, `HTTP 206`/`416` streaming without cookies, tampered/expired/deleted-job rejection, and backward-compatible `/artifacts` behavior in `kizoven-api/tests/test_media_delivery.py`.

## 3. Documentation & Full Verification

- [x] 3.1 Update `docs/living/ARCHITECTURE.md` to document split playback grants (cookie-free `HTTP 206 Range` with auto-renewal metadata for rendered and clean raw clips) vs. attachment download grants without recording metrics or test counts, and verify `openspec validate --all --strict` passes.
- [x] 3.2 Run targeted tests (`tests/test_media_delivery.py`, `tests/test_api.py`) and then the full `kizoven-api` pytest suite (`env -u PROBE_TIMEOUT_SEC DATABASE_URL="postgresql://autoclipper:autoclipper@127.0.0.1:5432/autoclipper_test" STORAGE_BACKEND=local COMPUTE_BACKEND=local .venv/bin/python -m pytest -q --tb=short`) and confirm zero failures.

## Workflow follow-up

- Review `git diff` and verify against OpenSpec requirements before archiving `split-media-delivery`.
- Archive the change, commit locally, and update `Kokpit Kizoven`.
