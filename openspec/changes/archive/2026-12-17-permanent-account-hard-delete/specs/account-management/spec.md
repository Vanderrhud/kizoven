# Account Management Spec Delta

## ADDED Requirements

### Requirement: Permanent Account Deletion

The system SHALL accept self-service `DELETE /api/account` only from an authenticated session with the existing origin protection and exact JSON confirmation `{"confirmation":"DELETE"}`. It SHALL atomically erase the account and its owned workspace records, invalidate every session, and clear the session and hint cookies on a committed deletion response.

#### Scenario: Invalid confirmation or authorization
- **WHEN** the caller omits or changes the confirmation, lacks a valid session, or fails the origin check
- **THEN** the API returns `400` or `422` for invalid confirmation, `401` for missing or invalid authentication, or `403` for a rejected origin, as applicable, without deleting data or invalidating sessions

#### Scenario: Owned records are erased atomically
- **WHEN** a valid confirmed request commits for an account with no active owned work
- **THEN** the user's jobs, blocks, queue items, clips, identities, sessions, credit account, credit ledger, and user row are gone together, and both `kizoven_session` and `kizoven_auth_hint` cookies are cleared

#### Scenario: Erasure transaction fails
- **WHEN** database erasure fails before commit
- **THEN** the operation rolls back, storage cleanup does not start, and the API returns a failure without clearing cookies or invalidating sessions

#### Scenario: Prior sessions and credentials lose access
- **WHEN** a previously issued session cookie or the deleted account's prior email credentials are used after erasure
- **THEN** the old cookie receives `401 Unauthorized` on authenticated endpoints including account, billing, job, and artifact endpoints, and email sign-in receives `401 Unauthorized` until a new email identity is registered

#### Scenario: The email and verified Google identity can be used again
- **WHEN** someone signs up with the deleted account's normalized email or signs in with its verified Google identity after deletion
- **THEN** normal signup or Google registration and linking rules apply, with no reservation from the deleted account, and any new account has a new user ID, an empty workspace, and zero credits on first billing access

#### Scenario: Deletion is scoped to the caller
- **WHEN** the caller erases their account while other users or legacy unowned jobs exist
- **THEN** other users' account and workspace records, sessions, billing, jobs, and artifacts remain intact, and legacy unowned jobs and their artifacts remain intact

### Requirement: Active Work Blocks Account Deletion

The system SHALL reject confirmed account deletion with `409 Conflict` and `{"detail":"account_has_active_jobs"}` if any owned job has queued or in-flight work. The active-work check and account erasure SHALL be serialized with admission of work capable of creating or changing owned records or artifacts.

#### Scenario: Jobs with active work
- **WHEN** an owned job is `queued` or `running`, has a `queued` or `claimed` queue item, a `running` block, a clip with `render_status = rendering`, or live execution, local upload, or billing settlement
- **THEN** the API returns the active-work conflict and preserves the account, sessions, jobs, billing, and artifacts

#### Scenario: Cancelled or completed status can precede worker exit
- **WHEN** a job displays a terminal status while its worker, including a clip rerender, can still publish artifacts or settle charges
- **THEN** the API returns the active-work conflict until that work has drained

#### Scenario: Idle jobs and other owners do not block erasure
- **WHEN** the caller's jobs are idle, including jobs paused in `awaiting_selection` or left partially complete in `in_progress`, and any active jobs belong to other users
- **THEN** active-work protection permits deletion and other users' work continues

#### Scenario: Work starts concurrently with account deletion
- **WHEN** an owned job creation, upload, enqueue, run, selection, or rerender races account deletion
- **THEN** admitted active work prevents erasure, idle committed records are included in erasure, or committed erasure prevents the competing request from creating records or writing artifacts

### Requirement: Durable Account Artifact Erasure

The system SHALL remove owned job workspaces and their stored uploads and generated artifacts after database erasure commits. It SHALL durably record pending cleanup with that commit, retry incomplete cleanup across restarts, and report cleanup complete only after verifying erasure and resolving outstanding writes.

#### Scenario: Storage cleanup completes
- **WHEN** the account deletion transaction commits and all required local and object storage cleanup is verified within the request
- **THEN** the API returns `200 OK` with `{"deleted":true,"cleanup_pending":false}`

#### Scenario: Storage cleanup is pending
- **WHEN** database erasure commits but storage is unavailable, cleanup exceeds the request budget, or a previously issued upload grant can still write data
- **THEN** the API returns `202 Accepted` with `{"deleted":true,"cleanup_pending":true}`, the old workspace cannot be accessed through authenticated endpoints, and cleanup continues without requiring an authenticated retry

#### Scenario: A prior direct upload writes after the first storage sweep
- **WHEN** R2 accepts an in-flight or still-valid upload for a deleted job after its initial sweep
- **THEN** cleanup removes the late object and remains pending until writes have quiesced and a subsequent sweep verifies the job's storage is empty

## MODIFIED Requirements

### Requirement: Live Frontend Account Workspace Integration

The `kizoven-app` `/account` workspace SHALL integrate directly with `/api/account/*` endpoints, eliminate browser `localStorage` preference storage, and keep global session UI synchronized.

#### Scenario: Hydrating and updating profile and notification toggles
- **WHEN** an authenticated user opens `/account` and saves a new display name or toggles a notification preference
- **THEN** the UI calls `PATCH /api/account/profile`, persists changes in PostgreSQL without reading or writing `kizoven.account.prefs.v1`, and immediately updates the displayed name and initials in `AuthSessionProvider`, `AppShell`, and `UserAvatarMenu`

#### Scenario: Rendering password and session controls by provider capability
- **WHEN** an authenticated user opens `/account`
- **THEN** Email + Password users (`has_password: true`) can submit a password change to `POST /api/account/password`, OAuth-only users see an informational note instead of a broken form, active sessions render live from `GET /api/account/sessions` with per-session revoke and "Sign out of all devices" wired to `POST /api/account/sessions/revoke-all` (redirecting to `/login`), and the danger zone explains permanent deletion of the account, projects, media, and credits and requires exact `DELETE` before submitting `DELETE /api/account`

#### Scenario: Active work prevents deletion in the workspace
- **WHEN** the account deletion request returns the active-work conflict
- **THEN** the workspace keeps the current session and browser assets, and prompts the user to wait for active jobs to finish or cancel them and try again after they stop

#### Scenario: Committed deletion clears this user's browser assets
- **WHEN** the current browser receives a committed deletion response
- **THEN** the workspace removes only the deleted user's saved upscaler assets from this browser and origin, clears the authenticated workspace state, and redirects to `/login`, distinguishing completed erasure from pending media cleanup

#### Scenario: Browser storage is unavailable after account deletion
- **WHEN** the account deletion commits but the current browser denies access to local storage
- **THEN** the workspace still clears the authenticated state and redirects to `/login` without claiming that saved browser assets were erased

## REMOVED Requirements

### Requirement: Soft Account Deactivation

**Reason**: Permanent self-service erasure replaces deactivation and historical record preservation.

**Migration**: Use the same `DELETE /api/account` endpoint and exact confirmation with the new permanent deletion response contract. Previously deactivated accounts remain disabled pending separately authorized remediation.
