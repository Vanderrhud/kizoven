# assets-library-pagination Specification

## Purpose

Provide bounded, deterministic keyset cursor pagination for authenticated user job and clip listing endpoints (`GET /api/jobs` and `GET /api/clips`) without breaking existing API consumers.

## Requirements

### Requirement: Bounded Keyset Pagination for User Jobs

`GET /api/jobs` SHALL support optional `limit` (default `50`, minimum `1`, maximum `100`) and opaque `cursor` query parameters to return strictly user-owned jobs ordered deterministically by `created_at DESC, job_id DESC`. The response MUST retain the `jobs` array and include `limit`, `has_more`, and `next_cursor` (`null` when `has_more` is `false`).

#### Scenario: Default unparameterized job listing remains backward-compatible
- **WHEN** an authenticated user calls `GET /api/jobs` without `limit` or `cursor`
- **THEN** the API returns up to `50` user-owned jobs ordered newest first with `limit: 50`, `has_more`, and `next_cursor`

#### Scenario: Walking multiple pages with tie-breaker ordering
- **WHEN** an authenticated user has jobs sharing identical `created_at` timestamps and iterates `GET /api/jobs?limit=2` using each returned `next_cursor`
- **THEN** every owned job appears exactly once across pages in `created_at DESC, job_id DESC` order, and the final page returns `has_more: false` and `next_cursor: null`

#### Scenario: Enrichment is bounded to returned page items
- **WHEN** an authenticated user with many jobs requests `GET /api/jobs?limit=2`
- **THEN** the API returns only those 2 enriched jobs without enriching items outside the requested page

### Requirement: Bounded Keyset Pagination for User and Job Clips

`GET /api/clips` SHALL support optional `limit` (default `50`, minimum `1`, maximum `100`) and opaque `cursor` query parameters in both user-wide listing mode (`job_id` omitted, ordered by `created_at DESC, job_id DESC, clip_id DESC`) and job-scoped listing mode (`job_id` provided, ordered by `clip_id ASC`). The response MUST retain the `clips` array and include `limit`, `has_more`, and `next_cursor`.

#### Scenario: User-wide clip listing paginates deterministically
- **WHEN** an authenticated user iterates `GET /api/clips?limit=2` using `next_cursor` while multiple clips share identical `created_at` timestamps
- **THEN** every owned clip appears exactly once in `created_at DESC, job_id DESC, clip_id DESC` order and never leaks another user's clips

#### Scenario: Job-scoped clip listing paginates in clip_id order
- **WHEN** an authenticated user iterates `GET /api/clips?job_id=<id>&limit=2` using `next_cursor`
- **THEN** clips belonging to that owned job appear exactly once in `clip_id ASC` order with `has_more` and `next_cursor` accurately populated

### Requirement: Strict Cursor and Limit Validation

`GET /api/jobs` and `GET /api/clips` MUST validate `limit` bounds (`1..100`) and verify that any supplied `cursor` is well-formed, matches the requested listing mode (`jobs`, user-wide `clips`, or job-scoped `job_clips`), and matches `job_id` when job-scoped.

#### Scenario: Out-of-range limit is rejected
- **WHEN** an authenticated user calls `GET /api/jobs?limit=0`, `GET /api/jobs?limit=101`, or `GET /api/clips?limit=0`
- **THEN** the API rejects the request with `422 Unprocessable Entity`

#### Scenario: Malformed or mismatched cursor is rejected
- **WHEN** an authenticated user passes a corrupted string, a jobs cursor to `GET /api/clips`, a user-wide clips cursor to `GET /api/clips?job_id=<id>`, or a job-scoped cursor for a different `job_id`
- **THEN** the API rejects the request with `400 Bad Request`
