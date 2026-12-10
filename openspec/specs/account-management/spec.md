# account-management Specification

## Purpose

Provide first-party account management for Kizoven users backed by PostgreSQL, including profile and notification preference updates, password changes for Email + Password accounts, active session inspection and revocation, and soft account deactivation.

## Requirements

### Requirement: Profile and Notification Preferences Persistence

The system SHALL persist user display names and email notification preferences (`notify_job_finished` and `notify_product_updates`) in PostgreSQL and expose them via authenticated `GET /api/account` and `PATCH /api/account/profile` endpoints.

#### Scenario: Fetching authenticated account state
- **WHEN** an authenticated user sends `GET /api/account` with a valid session cookie
- **THEN** the system returns `200 OK` with `user_id`, `email`, `name`, `avatar_url`, `auth_providers`, `has_password`, `notify_job_finished`, `notify_product_updates`, `created_at`, and `updated_at` without exposing password hashes or session token digests

#### Scenario: Updating display name and notification preferences
- **WHEN** an authenticated user sends `PATCH /api/account/profile` with valid fields (`name` trimmed to 2..120 characters and/or boolean `notify_job_finished`, `notify_product_updates`) from an allowed origin
- **THEN** the system persists the updated values in PostgreSQL, updates `updated_at`, and returns `200 OK` with the updated account profile

#### Scenario: Rejecting invalid or empty profile update
- **WHEN** an authenticated user sends `PATCH /api/account/profile` with an empty payload, whitespace-only display name shorter than 2 characters, or display name exceeding 120 characters
- **THEN** the system rejects the request with `400 Bad Request` or `422 Unprocessable Content` without modifying the database record

### Requirement: Email Account Password Change

The system SHALL allow users with an `'email'` password identity to change their password via `POST /api/account/password` after verifying their current password in constant time.

#### Scenario: Successful password change
- **WHEN** an authenticated user with a password identity submits the matching `current_password` and a valid distinct `new_password` (minimum 8 characters, maximum 1024 UTF-8 bytes) to `POST /api/account/password`
- **THEN** the system hashes and stores the new salted `scrypt` password hash in `auth_identities`, revokes all other active sessions belonging to that user while keeping the current session active, and returns `200 OK`

#### Scenario: Incorrect current password
- **WHEN** an authenticated user submits an incorrect `current_password` to `POST /api/account/password`
- **THEN** the system verifies the mismatch in constant time and returns `400 Bad Request` without modifying the stored password hash or invalidating existing sessions

#### Scenario: Password change rejected for passwordless OAuth-only account
- **WHEN** an authenticated user who only has a Google OAuth identity and no `'email'` password identity calls `POST /api/account/password`
- **THEN** the system rejects the request with `400 Bad Request` explaining that the account signs in via Google OAuth

#### Scenario: Weak or unchanged new password rejected
- **WHEN** an authenticated user submits a `new_password` shorter than 8 characters, exceeding 1024 UTF-8 bytes, or identical to `current_password`
- **THEN** the system rejects the request with `400 Bad Request` or `422 Unprocessable Content` without modifying the stored hash

### Requirement: Active Session Listing and Revocation

The system SHALL allow authenticated users to inspect active server sessions (`GET /api/account/sessions`), revoke a specific owned session (`DELETE /api/account/sessions/{session_id}`), and revoke all active sessions (`POST /api/account/sessions/revoke-all`).

#### Scenario: Listing active user sessions
- **WHEN** an authenticated user sends `GET /api/account/sessions`
- **THEN** the system returns `200 OK` with the user's non-revoked, non-expired sessions ordered newest first, including `session_id`, `created_at`, `last_seen_at`, `expires_at`, `user_agent`, `ip_address`, and `is_current` (true only for the caller's active cookie session), without exposing `token_hash`

#### Scenario: Revoking another active session
- **WHEN** an authenticated user sends `DELETE /api/account/sessions/{session_id}` targeting another active session owned by the same user
- **THEN** the system sets `revoked_at` on that session, preserves the caller's current session, and returns `200 OK`

#### Scenario: Revoking unknown or another user's session
- **WHEN** an authenticated user sends `DELETE /api/account/sessions/{session_id}` for a non-existent session, an already-revoked session, or a session owned by a different user
- **THEN** the system returns `404 Not Found`

#### Scenario: Revoking all active sessions
- **WHEN** an authenticated user sends `POST /api/account/sessions/revoke-all`
- **THEN** the system marks every active session for that user as revoked in PostgreSQL, clears both `kizoven_session` and `kizoven_auth_hint` cookies on the response, and returns `200 OK`

### Requirement: Soft Account Deactivation

The system SHALL support explicit self-service soft deactivation via `DELETE /api/account`, disabling sign-in and revoking all sessions while preserving historical records and email reservation.

#### Scenario: Deactivation without explicit confirmation rejected
- **WHEN** an authenticated user sends `DELETE /api/account` without payload `{"confirmation": "DELETE"}`
- **THEN** the system rejects the request with `400 Bad Request` or `422 Unprocessable Content` without deactivating the user or revoking sessions

#### Scenario: Confirmed account deactivation
- **WHEN** an authenticated user sends `DELETE /api/account` with `{"confirmation": "DELETE"}` from an allowed origin
- **THEN** the system atomically sets `is_active = FALSE` and `deactivated_at` to the current timestamp, revokes all active sessions for the user, clears auth cookies, and returns `200 OK`

#### Scenario: Deactivated user blocked from further access
- **WHEN** a previously authenticated client or credentials for a deactivated user attempt `GET /api/auth/me`, `POST /api/auth/login`, or Google OAuth sign-in
- **THEN** session lookup returns `401 Unauthorized`, login returns `401 Unauthorized`, and Google OAuth redirects with `account_disabled` while historical job/clip records remain intact

### Requirement: Live Frontend Account Workspace Integration

The `kizoven-app` `/account` workspace SHALL integrate directly with `/api/account/*` endpoints, eliminate browser `localStorage` preference storage, and keep global session UI synchronized.

#### Scenario: Hydrating and updating profile and notification toggles
- **WHEN** an authenticated user opens `/account` and saves a new display name or toggles a notification preference
- **THEN** the UI calls `PATCH /api/account/profile`, persists changes in PostgreSQL without reading or writing `kizoven.account.prefs.v1`, and immediately updates the displayed name and initials in `AuthSessionProvider`, `AppShell`, and `UserAvatarMenu`

#### Scenario: Rendering password and session controls by provider capability
- **WHEN** an authenticated user opens `/account`
- **THEN** Email + Password users (`has_password: true`) can submit a password change to `POST /api/account/password`, OAuth-only users see an informational note instead of a broken form, active sessions render live from `GET /api/account/sessions` with per-session revoke and "Sign out of all devices" wired to `POST /api/account/sessions/revoke-all` (redirecting to `/login`), and confirmed `"DELETE"` submits `DELETE /api/account` and redirects to `/login`
