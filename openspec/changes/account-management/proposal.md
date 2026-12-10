# Proposal

## Why

The `/account` page in `kizoven-app` currently stores display name and notification preferences only in browser `localStorage` (`kizoven.account.prefs.v1`), offers no password-change flow for Email + Password accounts, renders only a static current-device card whose "Sign out all devices" action calls single-session logout, and shows a stub toast for account deletion. Persisting account management in PostgreSQL via `kizoven-api` completes first-party account controls ([DECISIONS.md](../../../docs/static/DECISIONS.md) `D-005`, `D-009`) with zero dependency on credit pricing or production domain rollout.

## What Changes

- Extend PostgreSQL `users` and `auth_sessions` tables in `kizoven-api` with persistent notification preference flags (`notify_job_finished`, `notify_product_updates`), soft-deactivation timestamp (`deactivated_at`), and session client metadata (`user_agent`, `ip_address`).
- Add authenticated `/api/account/*` endpoints in `kizoven-api` for reading and updating profile/notification preferences (`GET /api/account`, `PATCH /api/account/profile`), changing passwords on Email + Password accounts (`POST /api/account/password`), listing and revoking active sessions (`GET /api/account/sessions`, `DELETE /api/account/sessions/{session_id}`, `POST /api/account/sessions/revoke-all`), and soft-deactivating accounts (`DELETE /api/account`).
- Update `user-auth` session creation and user serialization to record session client metadata and return additive preference and `has_password` capability fields on user responses.
- Replace browser `localStorage` preference persistence and stub actions in `kizoven-app` `/account` (`AccountWorkspace.tsx`) with live `/api/account/*` API integration and real-time sync with `AuthSessionProvider` (`AppShell` and `UserAvatarMenu`).
- Update `docs/living/ARCHITECTURE.md` to reflect PostgreSQL-backed account preferences and `/api/account/*` lifecycle flows.

## Capabilities

### New Capabilities

- `account-management`: First-party user profile and notification preference management, Email + Password password changes, active session listing and revocation, and soft account deactivation across `kizoven-api` and `kizoven-app`.

### Modified Capabilities

- `user-auth`: Capture sanitized `user_agent` and `ip_address` metadata on persisted `auth_sessions` during signup, login, and OAuth callback, and expose additive preference and `has_password` fields on authenticated user profile payloads.

## Impact

- `kizoven-api`: `app/auth/store.py`, `app/auth/dependencies.py`, `app/auth/routes.py`, new `app/auth/account_routes.py`, `app/main.py`, and `tests/test_auth.py` / account test suite.
- `kizoven-app`: `src/lib/auth-api.ts`, new `src/lib/account-api.ts`, `src/lib/workspace-adapter.ts`, `src/components/auth/AuthSessionProvider.tsx`, `src/components/account/AccountWorkspace.tsx`, `messages/en.json`, and frontend tests.
- Documentation: `docs/living/ARCHITECTURE.md` (updated during implementation per `AGENTS.md`).
- Explicitly out of scope: credit ledger/billing, payment gateways, email address changes, email verification or forgot-password email delivery (still deferred per `D-009`), avatar file uploads, and hard-purging historical job/clip records.
