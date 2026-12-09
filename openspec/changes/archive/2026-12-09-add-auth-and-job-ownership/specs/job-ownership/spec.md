# Job Ownership and API Authorization

## Purpose

Enforce mandatory session authentication and strict per-user ownership isolation across all Video Clipper API, job, clip, artifact, SSE, and URL-probing endpoints.

## ADDED Requirements

### Requirement: Mandatory Authentication on All Clipper and Probe Endpoints

The backend API SHALL require a valid authenticated session on `/api/probe`, `POST /api/jobs`, `GET /api/jobs`, `GET /api/clips`, and all `/api/jobs/{job_id}*` endpoints, leaving only `/api/health`, `/api/blocks`, and public `/api/auth/*` endpoints unauthenticated.

#### Scenario: Unauthenticated probe or job listing request
- **WHEN** an unauthenticated client calls `POST /api/probe`, `POST /api/jobs`, `GET /api/jobs`, or `GET /api/clips`
- **THEN** the API rejects the request with `401 Unauthorized`

#### Scenario: Unauthenticated job mutation, artifact, or SSE request
- **WHEN** an unauthenticated client calls any `/api/jobs/{job_id}*` route (`/enqueue`, `/cancel`, `/select-clips`, `/upload-url`, `/upload-local`, `/events`, `/run/{block_name}`, `/run-all`, `/artifacts/{artifact_name:path}`, `/clips/{clip_id}/editor`, `PATCH /clips/{clip_id}`, `/clips/{clip_id}/rerender`, or `DELETE /jobs/{job_id}`)
- **THEN** the API rejects the request with `401 Unauthorized`

### Requirement: Server-Derived Ownership Binding

The API MUST derive job ownership exclusively from the authenticated session on `POST /api/jobs` and ignore any client-supplied `user_id` field.

#### Scenario: Client attempts to spoof user_id on job creation
- **WHEN** User A sends `POST /api/jobs` with `"user_id": "user_b"` in the JSON payload
- **THEN** the API creates the job with `user_id` set to User A's authenticated `user_id`, ignoring the spoofed body value

### Requirement: Strict Per-User Isolation and Legacy Row Inaccessibility

Every listing, retrieval, mutation, artifact download, clip edit/rerender, and SSE subscription SHALL enforce `job.user_id == current_user.user_id`, treating foreign or unowned (`user_id IS NULL`) jobs as nonexistent (`404 Not Found`).

#### Scenario: User lists jobs and clips
- **WHEN** User A calls `GET /api/jobs` or `GET /api/clips` while jobs and clips exist for User A, User B, and legacy `user_id IS NULL` records
- **THEN** the response contains only records whose `user_id` matches User A

#### Scenario: Cross-user access returns 404 without leaking existence
- **WHEN** User B calls any `GET`, `POST`, `PATCH`, `PUT`, or `DELETE` endpoint targeting `/api/jobs/{job_id}*` where the job belongs to User A
- **THEN** the API rejects the request with `404 Not Found` without mutating state or streaming artifacts/events

#### Scenario: Legacy unowned job is inaccessible via API
- **WHEN** any authenticated user calls `/api/jobs/{job_id}*` targeting a pre-auth job row where `user_id IS NULL`
- **THEN** the API rejects the request with `404 Not Found`

### Requirement: User-Scoped Deduplication and Active Job Limit

`POST /api/jobs` deduplication and the `1 User = 1 Active Job` limit MUST operate strictly within the scope of the authenticated user.

#### Scenario: Two different users submit the same source video concurrently
- **WHEN** User A and User B each call `POST /api/jobs` for the same `source_uri`
- **THEN** the system does not deduplicate User B into User A's job and does not block User B under User A's active-job limit
