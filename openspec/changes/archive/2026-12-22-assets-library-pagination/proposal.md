# Proposal: Assets Library Cursor Pagination

## Why

`GET /api/jobs` and `GET /api/clips` currently fetch and enrich every job or clip row owned by the authenticated user in a single unbounded query. As a creator accumulates projects and rendered clips across sessions, unbounded listing increases PostgreSQL scan cost, per-job artifact enrichment overhead, and response payload size. Adding backward-compatible keyset (cursor) pagination bounds every listing request to a fixed page size without breaking existing API clients.

## What Changes

- Add keyset cursor pagination parameters (`limit`, `cursor`) and pagination metadata (`limit`, `has_more`, `next_cursor`) to `GET /api/jobs` and `GET /api/clips`.
- Enforce strict deterministic ordering with tie-breakers (`created_at DESC, job_id DESC` for jobs; `created_at DESC, job_id DESC, clip_id DESC` for user-wide clips; `clip_id ASC` when `GET /api/clips` is filtered by `job_id`) so identical timestamps never drop or duplicate rows across pages.
- Add validated opaque URL-safe cursor encoding/decoding that binds each cursor to its listing mode (and `job_id` when filtered), rejecting malformed or mismatched cursors with `400 Bad Request`.
- Add PostgreSQL composite indexes supporting keyset pagination for `jobs` and `job_clips`, and keep existing internal `list_jobs` / `list_job_clips` repository methods backward-compatible.
- Bound job enrichment in `GET /api/jobs` strictly to the returned page items rather than enriching all historical jobs.

## Capabilities

### New Capabilities
- `assets-library-pagination`: Bounded, deterministic keyset cursor pagination for authenticated user job and clip listing endpoints (`GET /api/jobs` and `GET /api/clips`).

### Modified Capabilities
<!-- No existing requirement changes; existing auth and user-ownership isolation remain intact. -->

## Impact

- Backend storage & indexes: `kizoven-api/app/storage/db.py` (pagination cursor codec, `list_jobs_page`, `list_job_clips_page`, composite B-tree indexes).
- Backend HTTP routes: `kizoven-api/app/api/routes.py` (`GET /api/jobs`, `GET /api/clips`).
- Automated tests: `kizoven-api/tests/test_api.py` and `kizoven-api/tests/test_db_queue.py` (or dedicated `kizoven-api/tests/test_pagination.py`).
- Living documentation: `docs/living/ARCHITECTURE.md` (document paginated listing contracts on `/api/jobs` and `/api/clips`).
