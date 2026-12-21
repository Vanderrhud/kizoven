# Design: Assets Library Cursor Pagination

## Context

`GET /api/jobs` and `GET /api/clips` in `kizoven-api/app/api/routes.py` call `JobRepository.list_jobs()` and `JobRepository.list_job_clips()` in `kizoven-api/app/storage/db.py`, returning every row for the authenticated user without limits. Both `jobs.created_at` and `job_clips.created_at` are stored as UTC ISO-8601 `TEXT NOT NULL` timestamps. Existing internal callers, unit tests, and `kizoven-app` expect `{"jobs": [...]}` and `{"clips": [...]}` response keys to remain intact.

## Goals / Non-Goals

**Goals:**
- Provide deterministic, zero-drift keyset (cursor) pagination on `GET /api/jobs` and `GET /api/clips`.
- Avoid `OFFSET` scans and `COUNT(*)` overhead by fetching `limit + 1` rows with PostgreSQL row-value comparisons backed by composite indexes.
- Preserve backward compatibility for existing API callers and internal `list_jobs()` / `list_job_clips()` methods.
- Ensure cursor tokens are validated against listing mode and `job_id` scope.

**Non-Goals:**
- Changing frontend UI components in `kizoven-app` (deferred to the UI overhaul phase).
- Adding full-text search, sorting switches, or arbitrary filtering parameters in this change.
- Modifying ownership or authentication rules defined in `openspec/specs/job-ownership/spec.md`.

## Decisions

1. **Opaque URL-Safe Base64 JSON Cursor Codec (`encode_pagination_cursor` / `decode_pagination_cursor`)**
   - Cursors encode a compact JSON object using `base64.urlsafe_b64encode` (stripping trailing `=` padding and restoring it on decode) with explicit schema fields:
     - Jobs listing: `{"v": 1, "kind": "jobs", "created_at": "<iso>", "job_id": "<id>"}`
     - User-wide clips listing: `{"v": 1, "kind": "clips", "created_at": "<iso>", "job_id": "<id>", "clip_id": "<id>"}`
     - Job-scoped clips listing: `{"v": 1, "kind": "job_clips", "job_id": "<id>", "clip_id": "<id>"}`
   - Validation raises a dedicated `InvalidPaginationCursorError(ValueError)` on invalid base64, invalid JSON, wrong version/kind, missing/non-string fields, or mismatched `job_id`. Routes map `InvalidPaginationCursorError` to HTTP `400 Bad Request`.
   - *Rationale*: Self-contained and stateless (no server-side cursor cache), safe against cross-endpoint reuse, and easy to inspect in tests.

2. **Deterministic Tie-Breaker Ordering & `limit + 1` Lookahead**
   - `list_jobs_page(user_id=..., limit=50, cursor=None)`:
     - Orders by `created_at DESC, job_id DESC`.
     - When `cursor` is provided, filters with `(created_at, job_id) < (%s, %s)`.
     - Queries `LIMIT %s` with `limit + 1`; if `len(rows) > limit`, trims to `rows[:limit]`, sets `has_more = True`, and encodes `next_cursor` from the last returned row.
   - `list_job_clips_page(job_id=None, user_id=..., limit=50, cursor=None)`:
     - If `job_id` is omitted: orders by `created_at DESC, job_id DESC, clip_id DESC`, filters with `(created_at, job_id, clip_id) < (%s, %s, %s)`.
     - If `job_id` is provided: orders by `clip_id ASC`, filters with `clip_id > %s`, and validates `cursor.job_id == job_id`.
     - Uses the same `limit + 1` lookahead and attaches `clip_exports` only for the returned page rows.
   - Existing `list_jobs(...)` and `list_job_clips(...)` remain untouched for internal callers and existing DB tests (with deterministic tie-breakers added safely to their `ORDER BY` clauses).

3. **Composite B-Tree Indexes**
   - Add `CREATE INDEX IF NOT EXISTS idx_jobs_user_created_id ON jobs (user_id, created_at DESC, job_id DESC);`
   - Add `CREATE INDEX IF NOT EXISTS idx_job_clips_user_created_id ON job_clips (user_id, created_at DESC, job_id DESC, clip_id DESC);`
   - Job-scoped clip pagination already leverages the primary key `(job_id, clip_id)` plus `user_id` check.

4. **Default and Max Page Size**
   - FastAPI query parameter: `limit: int = Query(default=50, ge=1, le=100)` and `cursor: str | None = Query(default=None)`.
   - Keeps unparameterized callers returning up to 50 items while preventing unbounded payloads.

## Risks / Trade-offs

- **New inserts between page fetches**: Standard keyset pagination skips newly created rows newer than the cursor and never duplicates rows already seen, which is preferable to `OFFSET` drift for Assets Library feeds.
- **Deleted cursor anchor**: Because the cursor encodes `(created_at, job_id[, clip_id])` values rather than looking up the anchor row in the DB, deleting the last item of page 1 does not break fetching page 2.
