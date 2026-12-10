# Design

## Context

See [proposal.md](./proposal.md) for motivation and capability boundaries, and [ARCHITECTURE.md](../../../docs/living/ARCHITECTURE.md) / [DECISIONS.md](../../../docs/static/DECISIONS.md) (`D-005`, `D-008`, `D-009`) for existing auth and PostgreSQL setup.

Currently, `AuthRepository` (`kizoven-api/app/auth/store.py`) manages `users`, `auth_identities`, `auth_sessions`, and `oauth_states` in PostgreSQL, while `kizoven-app/src/components/account/AccountWorkspace.tsx` persists preferences in `localStorage` and leaves session management and deletion as stubs.

## Goals / Non-Goals

**Goals:**
- Evolve the existing PostgreSQL auth schema idempotently without external migration tooling overhead, matching `AuthRepository.init_db()`.
- Provide cohesive `/api/account/*` REST endpoints protected by session cookie authentication and CSRF `Origin`/`Referer` enforcement.
- Keep `AuthSessionProvider` (`kizoven-app`) and `/account` synchronized immediately without extra redundant page reloads.

**Non-Goals:**
- Introducing a credit ledger, billing state, payment gateway webhooks, or subscription tiers.
- Implementing email delivery adapters (forgot-password reset tokens, email address change confirmation, or actual outbound notification emails).
- Supporting password creation/linking for OAuth-only users before email verification exists (revisit when `D-009` email adapter lands).

## Decisions

### 1. Idempotent PostgreSQL Schema Extension in `AuthRepository.init_db()`
- **Decision:** Add `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` statements inside `AuthRepository.init_db()` for:
  - `users`: `notify_job_finished BOOLEAN NOT NULL DEFAULT TRUE`, `notify_product_updates BOOLEAN NOT NULL DEFAULT FALSE`, `deactivated_at TIMESTAMPTZ`.
  - `auth_sessions`: `user_agent TEXT`, `ip_address TEXT`.
- **Rationale:** Matches the existing repository pattern used by both `JobRepository` and `AuthRepository`, guaranteeing existing preview databases upgrade cleanly on startup without losing users or sessions.
- **Alternatives Considered:** Adding a standalone Alembic migration runner solely for five columns; rejected as premature operational complexity while single-app DDL idempotency is already established in `D-005`.

### 2. Separate `account_routes.py` Router Under `/api/account`
- **Decision:** Implement endpoints in `kizoven-api/app/auth/account_routes.py` (`APIRouter(prefix="/api/account")`) mounted alongside `auth_router`, backed by shared `AuthRepository` and a new `get_current_session_context` dependency in `dependencies.py` returning `(session_dict, AuthenticatedUser)`.
- **Rationale:** `/api/auth/*` remains cleanly scoped to authentication/OAuth handoffs while `/api/account/*` owns authenticated account lifecycle, and `session_id` becomes directly available for `is_current` session highlighting and excluding the caller's session on password change.
- **Alternatives Considered:** Overloading `/api/auth/*` routes; rejected to keep route responsibilities distinct and easier to audit.

### 3. `400 Bad Request` for Wrong `current_password` vs `401 Unauthorized` for Expired Sessions
- **Decision:** Return `400 Bad Request` when `POST /api/account/password` receives an incorrect `current_password` (and `400 Bad Request` for OAuth-only accounts without a password identity), reserving `401 Unauthorized` strictly for missing/expired/revoked session cookies.
- **Rationale:** Frontend fetch interceptors and session guards treat `401` as an expired session requiring re-login; using `400` prevents accidental forced logouts when a user mistypes their current password.
- **Alternatives Considered:** Returning `401` or `403` for bad `current_password`; rejected due to ambiguity with session invalidation and CSRF `403` rejections.

### 4. Password Change Revokes Other Sessions, Revoke-All & Deactivation Execute Atomically
- **Decision:**
  - `POST /api/account/password` verifies the current `scrypt` hash in constant time, writes the new hash, and revokes every active `auth_sessions` row where `user_id = %s AND session_id <> %s` inside one transaction.
  - `POST /api/account/sessions/revoke-all` revokes all active sessions for the user and clears `kizoven_session` + `kizoven_auth_hint` cookies.
  - `DELETE /api/account` verifies `confirmation == "DELETE"` via Pydantic validator, atomically sets `users.is_active = FALSE` + `deactivated_at = NOW()` + revokes all `auth_sessions` for that user, and clears auth cookies.
- **Rationale:** Invalidating peer sessions on password rotation mitigates stolen-session persistence without kicking out the user who just changed their password, while explicit `"DELETE"` confirmation and single-transaction deactivation prevent half-disabled account states.
- **Alternatives Considered:** Revoking *all* sessions including current on password change; rejected for poor UX when changing password from a trusted session.

### 5. Frontend Integration in `AccountWorkspace.tsx` and `AuthSessionProvider.tsx`
- **Decision:**
  - Create `kizoven-app/src/lib/account-api.ts` reusing `resolveAuthApiBaseUrl()` and `credentials: "include"`.
  - Expose `updateUser(user: AuthUser)` (or refresh) and cookie/state-reset sign-out helpers in `AuthSessionProvider` so profile name updates immediately propagate to `AppShell` and `UserAvatarMenu`, while revoke-all and account deletion clear React auth state cleanly without throwing redundant `/api/auth/logout` calls against already-cleared sessions.
  - Preserve the existing `studio-surface` single-card section layout in `AccountWorkspace.tsx` (adding a dedicated Change Password card alongside Profile, Notifications, Active Sessions, and Danger Zone without nested box-in-box containers).
- **Rationale:** Keeps UI state single-sourced from backend PostgreSQL and preserves visual hierarchy across desktop and `375px` mobile viewports.

## Risks / Trade-offs

- **Soft-deactivated email remains reserved** → Preventing email reuse protects ownership boundaries on historical `jobs` / `job_clips` and prevents unauthorized account takeovers; an admin restore or PII anonymization workflow can be built later if user-requested permanent erasure is required.
- **`X-Forwarded-For` IP accuracy** → In local dev without Caddy, `X-Forwarded-For` is absent and `request.client.host` is used; behind Caddy in preview, taking the first valid IP from `X-Forwarded-For` avoids showing `127.0.0.1` for every browser session. Truncating `User-Agent` to 512 chars bounds DB row growth from malformed headers.
- **Residual `localStorage` values from pre-Stage-1 browsers** → Removing `localStorage` reads/writes from `AccountWorkspace.tsx` ensures backend values are always authoritative; stale `kizoven.account.prefs.v1` keys in a browser can optionally be cleared cleanly on mount or simply ignored.
