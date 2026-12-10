# user-auth Specification

## Purpose

Provide first-party session authentication and identity management for Kizoven across the creator workspace, public website, and backend API using `HttpOnly` opaque session cookies with Email + Password and env-configured Google OAuth.

## Requirements

### Requirement: Email and Password Registration and Sign-In

The system SHALL allow users to create accounts and authenticate via `POST /api/auth/signup` and `POST /api/auth/login` using normalized lowercase email addresses, salted password hashes, and opaque session cookies.

#### Scenario: Successful new account registration
- **WHEN** a user submits a valid display name, an unregistered email address (in any casing), and a password of at least 8 characters to `POST /api/auth/signup`
- **THEN** the system creates a new active user record with normalized lowercase email and a salted `scrypt` password hash, creates a persisted server session, sets the `HttpOnly` session cookie and non-sensitive hint cookie, and returns `201 Created` with the user profile (`user_id`, `email`, `name`, `avatar_url`, `auth_providers`)

#### Scenario: Duplicate email registration
- **WHEN** a user submits an email address to `POST /api/auth/signup` that already matches an existing user (case-insensitive)
- **THEN** the system rejects the request with `409 Conflict` without issuing a session cookie or exposing the existing user's profile

#### Scenario: Invalid credentials on login
- **WHEN** a user submits an unknown email or an incorrect password to `POST /api/auth/login`
- **THEN** the system verifies the failure in constant time and rejects the request with `401 Unauthorized` without indicating whether the email exists

#### Scenario: Successful email login
- **WHEN** a user submits matching credentials for an active account to `POST /api/auth/login`
- **THEN** the system creates a new persisted session, sets the `HttpOnly` session cookie and hint cookie, and returns `200 OK` with the authenticated user profile

### Requirement: Session Lookup and Sign-Out

The system SHALL verify active sessions on `GET /api/auth/me` and revoke sessions on `POST /api/auth/logout`.

#### Scenario: Active session inspection
- **WHEN** a client sends `GET /api/auth/me` with a valid, non-expired, non-revoked session cookie
- **THEN** the system returns `200 OK` with the authenticated user's profile without exposing password hashes or session token digests

#### Scenario: Missing, expired, or revoked session on lookup
- **WHEN** a client sends `GET /api/auth/me` with no cookie, an invalid token, or an expired/revoked session
- **THEN** the system returns `401 Unauthorized`

#### Scenario: Logout revokes server session and clears cookies
- **WHEN** an authenticated client calls `POST /api/auth/logout`
- **THEN** the system revokes the corresponding persisted session record, clears both the `HttpOnly` session cookie and the hint cookie, and returns `200 OK`

### Requirement: Env-Configured Google OAuth with PKCE

The system SHALL support Google OAuth 2.0 Authorization Code with PKCE via `GET /api/auth/google/start` and `GET /api/auth/google/callback` when `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are configured, and advertise provider availability via `GET /api/auth/providers`.

#### Scenario: Provider discovery when Google OAuth is unconfigured
- **WHEN** a client calls `GET /api/auth/providers` while Google OAuth environment credentials are empty
- **THEN** the system returns `200 OK` indicating `email_password: true` and `google: false`

#### Scenario: Starting Google OAuth when unconfigured
- **WHEN** a client requests `GET /api/auth/google/start` while Google OAuth credentials are unset
- **THEN** the system returns `503 Service Unavailable` or redirects back to the frontend `/login` route with a sanitized error state

#### Scenario: Completing Google OAuth callback with verified state and PKCE
- **WHEN** Google redirects back to `GET /api/auth/google/callback` with a valid authorization `code` and matching unconsumed, non-expired `state`
- **THEN** the system exchanges the code with PKCE `code_verifier`, consumes the one-time `oauth_states` record, links or creates the user and Google `auth_identities` record for verified emails, creates a persisted session, sets the session and hint cookies, and redirects to the sanitized internal `next` path inside the workspace

#### Scenario: Rejecting replayed, expired, or invalid OAuth state
- **WHEN** a client calls `GET /api/auth/google/callback` with an unknown, expired, or already-consumed `state`
- **THEN** the system refuses to issue a session and redirects to the frontend `/auth/callback?error=oauth_state_invalid` error view

### Requirement: Origin and Redirect Safety

The system MUST protect cookie-authenticated mutating endpoints against Cross-Site Request Forgery and reject external redirect targets.

#### Scenario: Cross-origin mutating request rejected
- **WHEN** a browser sends a mutating request (`POST`, `PUT`, `PATCH`, or `DELETE`) authenticated by cookie whose `Origin` or `Referer` origin is not in `CORS_ALLOW_ORIGINS`
- **THEN** the system rejects the request with `403 Forbidden`

#### Scenario: Open redirect blocked on auth handoff
- **WHEN** a `next` parameter contains an external URL, protocol-relative path (`//`), or backslash smuggling
- **THEN** both backend OAuth redirects and frontend auth handoffs sanitize `next` back to `/`

### Requirement: Frontend Live Authentication and Credentialed Transport

The `kizoven-app` and `kizoven-web` frontends SHALL integrate live `/api/auth/*` session flows, gate workspace routes behind authentication, send credentials on all API/SSE/media requests, and hide unavailable email-delivery UI flows.

#### Scenario: Unauthenticated access to workspace route
- **WHEN** an unauthenticated user visits `/`, `/clipper`, `/upscaler`, `/assets`, `/account`, or `/billing` in `kizoven-app`
- **THEN** the workspace redirects the user to `/login?next=<encoded_current_path>` without rendering placeholder creator data

#### Scenario: Authenticated workspace session hydration and sign-out
- **WHEN** an authenticated user loads a workspace page in `kizoven-app`
- **THEN** `AppShell` and `UserAvatarMenu` display the user's real name, email, and initials from `/api/auth/me`, and clicking Log out invokes `POST /api/auth/logout` and redirects to `/login`

#### Scenario: Credentialed API, SSE, and artifact media requests
- **WHEN** `kizoven-app` executes API `fetch` calls, subscribes to job progress via `EventSource`, or renders artifact `<video>`/`<img>` elements from `kizoven-api`
- **THEN** requests include browser credentials (`credentials: "include"`, `withCredentials: true`, and `crossOrigin="use-credentials"`)

#### Scenario: Magic Link UI hidden until email delivery exists
- **WHEN** a user opens `/login` or `/signup` in `kizoven-app`
- **THEN** Email + Password (and Google OAuth button when `GET /api/auth/providers` reports `google: true`) are rendered, while Magic Link toggle and fake verification navigation are hidden

### Requirement: Session Client Metadata Recording

The system SHALL record sanitized client metadata (`user_agent` and `ip_address`) on each persisted `auth_sessions` record created during signup, login, and Google OAuth callback.

#### Scenario: Persisting client metadata on session creation
- **WHEN** a user authenticates via `POST /api/auth/signup`, `POST /api/auth/login`, or `GET /api/auth/google/callback`
- **THEN** the system stores the request `User-Agent` (normalized and truncated to at most 512 characters, or null if absent) and client IP address (first valid address from `X-Forwarded-For`, falling back to connection peer IP) alongside the hashed session token

### Requirement: Additive Account Capability Fields on Auth Payloads

Authenticated user profile responses returned by `GET /api/auth/me`, `POST /api/auth/signup`, and `POST /api/auth/login` SHALL include additive boolean fields `notify_job_finished`, `notify_product_updates`, and `has_password` alongside existing identity fields (`user_id`, `email`, `name`, `avatar_url`, `auth_providers`).

#### Scenario: Hydrating account capabilities from auth session lookup
- **WHEN** an authenticated client calls `GET /api/auth/me`
- **THEN** the response includes `notify_job_finished`, `notify_product_updates`, and `has_password` matching the database record (`has_password: true` when an `'email'` identity exists, `false` otherwise)
