# Proposal

## Why

Kizoven currently has no backend authentication, session validation, or job ownership enforcement (`docs/living/ARCHITECTURE.md`), so all `/api/*` job, clip, artifact, SSE, and probe routes remain unauthenticated and accept client-supplied `user_id` values. Establishing first-party authentication and strict backend ownership enforcement is the prerequisite for multi-user isolation and upcoming account/credit capabilities (`docs/living/PRODUCT.md`, `D-009`).

## What Changes

- **BREAKING**: Require authenticated sessions (`401 Unauthorized`) across `/api/probe`, `POST/GET /api/jobs`, `GET /api/clips`, and every `/api/jobs/{job_id}*` route, returning `404 Not Found` for jobs owned by another user or legacy rows with `user_id IS NULL`.
- Add first-party PostgreSQL-backed authentication in `kizoven-api` (`users`, `auth_identities`, `auth_sessions`, `oauth_states` tables) supporting Email + Password (`scrypt` hashing) and env-configured Google OAuth2 (Authorization Code + PKCE).
- Issue opaque `HttpOnly; SameSite=Lax` session cookies (`kizoven_session`) alongside a non-sensitive UI hint cookie (`kizoven_auth_hint`), with `Origin`/`Referer` validation on cookie-authenticated mutating endpoints.
- Enforce `user_id` assignment strictly from the verified session in `POST /api/jobs` (ignoring any client-supplied `user_id`) and scope `GET /api/jobs`, `GET /api/clips`, `1 User = 1 Active Job`, and job deduplication per authenticated user.
- Wire `kizoven-app` and `kizoven-web` to live `/api/auth/*` endpoints, protect workspace routes with login redirects, pass browser credentials on `fetch`/`EventSource`/media artifact requests, and hide Magic Link UI until an email delivery adapter is configured.

## Capabilities

### New Capabilities

- `user-auth`: First-party user registration, sign-in (Email + Password and env-configured Google OAuth PKCE), PostgreSQL-backed opaque `HttpOnly` session cookies, origin/CSRF guard, and frontend workspace session integration.
- `job-ownership`: Mandatory authentication on all job/clip/artifact/SSE/probe endpoints, server-derived `user_id` binding, per-user listing/deduplication/active-job limits, and cross-user isolation returning `404 Not Found`.

### Modified Capabilities

<!-- None: existing capabilities do not cover authentication or job ownership. -->

## Impact

- **`kizoven-api/`**: New `app/auth/` module (`passwords.py`, `sessions.py`, `google.py`, `dependencies.py`, `routes.py`), PostgreSQL auth tables & repository methods, `app/config.py`, `app/main.py`, `app/api/routes.py`, `app/orchestrator/runner.py` (user-scoped deduplication if applicable), `.env.example`, and test suite (`tests/test_auth.py`, `tests/test_api.py`).
- **`kizoven-app/`**: New `src/lib/auth-api.ts` + session context, credentialed `clipper-api.ts` (`fetch` + `EventSource` + media `crossOrigin`), live `AuthFormCard.tsx` (hiding Magic Link), `AuthCallbackView.tsx`, workspace auth guard, live `AppShell.tsx` / `UserAvatarMenu.tsx` logout, `messages/en.json`, and frontend tests.
- **`kizoven-web/`**: Align `src/lib/auth-hint.ts` with `kizoven_auth_hint`.
- **`docs/`**: Update `docs/living/ARCHITECTURE.md` and `README.md` upon implementation (`D-008`, `D-009`).
- **Out of Scope**: Email verification, magic-link login, password reset emails, account credits/billing ledger, and team/RBAC sharing.
