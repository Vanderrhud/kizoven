# Tasks: Assets Library Cursor Pagination

## 1. Repository Cursor Codec, Indexes, and Paged Queries

- [x] 1.1 Add `InvalidPaginationCursorError`, `encode_pagination_cursor`, and `decode_pagination_cursor` in `kizoven-api/app/storage/db.py` covering `jobs`, user-wide `clips`, and job-scoped `job_clips` cursors, and verify codec round-trip and rejection unit tests pass.
- [x] 1.2 Add composite B-tree indexes (`idx_jobs_user_created_id`, `idx_job_clips_user_created_id`) and deterministic tie-breaker `ORDER BY` clauses in `kizoven-api/app/storage/db.py`, and verify schema initialization succeeds against PostgreSQL.
- [x] 1.3 Implement `JobRepository.list_jobs_page(...)` and `JobRepository.list_job_clips_page(...)` using `limit + 1` lookahead and row-value keyset filtering while preserving backward-compatible `list_jobs(...)` and `list_job_clips(...)`, and verify repository pagination tests pass against PostgreSQL.

## 2. Paginated HTTP Endpoints & Documentation

- [x] 2.1 Update `GET /api/jobs` and `GET /api/clips` in `kizoven-api/app/api/routes.py` to accept `limit` (`default=50, ge=1, le=100`) and `cursor`, map `InvalidPaginationCursorError` to `400 Bad Request`, bound `runner.enrich_job` strictly to returned page items, and return `limit`, `has_more`, and `next_cursor` alongside `jobs`/`clips`; verify API tests in `kizoven-api/tests/test_pagination.py` cover multi-page walks, identical timestamps, user isolation, job-scoped clip pagination, invalid limits (`422`), and invalid/mismatched cursors (`400`).
- [x] 2.2 Document the paginated `GET /api/jobs` and `GET /api/clips` contracts in `docs/living/ARCHITECTURE.md` and verify consistency with implemented routes.

## 3. Verification

- [x] 3.1 Run affected pagination/API/DB tests and the full `kizoven-api` pytest suite against `autoclipper_test` plus `openspec validate --all --strict`, confirming zero failures.

## Workflow follow-up

- Archive the change via `openspec archive` after verification passes and commit locally on `feat/reconstruct-6block-core`.
