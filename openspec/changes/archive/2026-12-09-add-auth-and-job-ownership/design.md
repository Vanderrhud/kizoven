# Design

## Context

See `proposal.md` for motivation and scope, and `docs/static/DECISIONS.md` (`D-005`, `D-007`, `D-008`, `D-009`) for foundational architectural constraints.

Currently `kizoven-api` initializes `jobs` and `job_clips` tables with a nullable `user_id` column and `(user_id, created_at DESC)` index (`kizoven-api/app/storage/db.py`), `kizoven-api/app/main.py` already mounts `CORSMiddleware` with `allow_credentials=True` when `cors_allow_origins` is populated, `kizoven-app` renders unbacked auth screens (`AuthFormCard`, `AuthCallbackView`) and `getWorkspaceSummaryPlaceholder()`, and `kizoven-web` reads a `kizoven_session=` client cookie hint (`auth-hint.ts`).

## Goals / Non-Goals

**Goals:**
- Provide self-contained PostgreSQL-backed session authentication in `kizoven-api` (`users`, `auth_identities`, `auth_sessions`, `oauth_states`) with zero external SaaS auth dependency.
- Authenticate browser `fetch`, SSE (`EventSource`), and `<video>` / `<img>` artifact URLs uniformly via an `HttpOnly` session cookie.
- Support Email + Password immediately and Google OAuth2 (PKCE) automatically whenever `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are configured in environment settings.
- Lock down every `/api/probe`, `/api/jobs*`, and `/api/clips` endpoint behind authenticated session verification and `job.user_id == current_user.user_id` ownership checks (returning `404` on foreign or `user_id IS NULL` records).
- Wire `kizoven-app` and `kizoven-web` to live `/api/auth/*` endpoints without disrupting existing Video Clipper or Image Upscaler flows.

**Non-Goals:**
- Outbound email sending (email verification, magic-link sign-in, password reset) — deferred until an email adapter exists.
- Account credit ledger, billing webhooks, and subscription enforcement (tracked separately in Inbox #2).
- Multi-user shared workspaces or team RBAC roles.

## Decisions

### 1. First-Party `kizoven-api` Auth + `HttpOnly` Opaque Session Cookie
- **Choice**: Store users, identities, and hashed opaque session tokens (`sha256(token)`) in PostgreSQL, delivered via an `HttpOnly; SameSite=Lax` cookie (`kizoven_session` by default).
- **Rationale**: `EventSource` and `<video src="...">` / `<img src="...">` elements cannot attach custom `Authorization: Bearer` headers. An `HttpOnly` cookie authenticates REST requests, SSE streams, and media artifact streaming identically across subdomains/ports when `CORS_ALLOW_ORIGINS` is configured.
- **Alternatives**: Better Auth / Auth.js inside `kizoven-app` with JWT verification in FastAPI, or external managed SaaS (Clerk/Cognito) — both rejected in `D-009` to keep users, sessions, jobs, and future credits in one ACID PostgreSQL boundary.

### 2. Dual Cookie Pattern (`kizoven_session` + `kizoven_auth_hint`)
- **Choice**: Keep `kizoven_session` strictly `HttpOnly` (never readable from JS) while setting a companion non-sensitive `kizoven_auth_hint=1` cookie (`HttpOnly=False`, same domain/expiry) for `kizoven-web/src/lib/auth-hint.ts`.
- **Rationale**: Allows the marketing site navbar (`kizoven-web`) to reflect likely login status without exposing the actual session secret to XSS, while `/api/auth/me` remains the authoritative check inside `kizoven-app`.

### 3. Stdlib `scrypt` Password Hashing + PostgreSQL Auth Store
- **Choice**: Use Python stdlib `hashlib.scrypt` with per-user 16-byte random salt (`secrets.token_bytes`) and constant-time `hmac.compare_digest` verification, encoded as `$scrypt$n=...$r=...$p=...$<salt_b64>$<hash_b64>` so algorithm parameters can migrate smoothly later.
- **Rationale**: Zero extra native dependencies in `kizoven-api`, deterministic across environments, and safe against timing attacks.

### 4. Backend Module & Schema Layout
- **Module layout** under `kizoven-api/app/auth/`:
  - `passwords.py`: password normalization/validation, `scrypt` hashing & constant-time verify.
  - `store.py` (or dedicated methods on `AuthRepository` sharing the same `_PostgresConnectionPool` pattern in `app/storage/db.py`): DDL and transactional queries for:
    - `users (user_id PK, email UNIQUE, name, avatar_url, is_active, created_at, updated_at)`
    - `auth_identities (identity_id PK, user_id FK -> users ON DELETE CASCADE, provider, provider_user_id, password_hash, email, created_at, UNIQUE(provider, provider_user_id))`
    - `auth_sessions (session_id PK, token_hash UNIQUE, user_id FK -> users ON DELETE CASCADE, expires_at, revoked_at, created_at, last_seen_at)`
    - `oauth_states (state PK, code_verifier, next_path, expires_at, consumed_at, created_at)`
  - `google.py`: Google OIDC discovery/auth URL generation with PKCE (`S256`) and `httpx` token + `userinfo` exchange.
  - `dependencies.py`: `get_current_user` (raises `401` when absent/invalid/expired), `get_optional_user`, and `enforce_cookie_csrf_origin` checking `Origin` / `Referer` on mutating requests when authenticated via session cookie.
  - `routes.py`: `APIRouter(prefix="/api/auth")` exposing:
    - `GET /api/auth/providers`
    - `POST /api/auth/signup`
    - `POST /api/auth/login`
    - `POST /api/auth/logout`
    - `GET /api/auth/me`
    - `GET /api/auth/google/start`
    - `GET /api/auth/google/callback`
- **Configuration additions** in `kizoven-api/app/config.py`:
  - `auth_session_ttl_days: int = 14`
  - `auth_cookie_name: str = "kizoven_session"`
  - `auth_hint_cookie_name: str = "kizoven_auth_hint"`
  - `auth_cookie_domain: str = ""`
  - `auth_cookie_secure: bool = False` (set `True` behind HTTPS in production)
  - `auth_cookie_samesite: Literal["lax", "strict", "none"] = "lax"`
  - `auth_app_base_url: str = "http://localhost:3011"`
  - `google_client_id: str = ""`
  - `google_client_secret: str = ""`
  - `google_oauth_redirect_uri: str = ""`

### 5. Ownership Enforcement Strategy (`404` on Foreign & Legacy `NULL` Jobs)
- **Choice**: Introduce a route helper `_require_owned_job(repo, job_id, current_user)` used by every `/api/jobs/{job_id}*` handler. If `job` is missing, `job["user_id"] is None`, or `job["user_id"] != current_user.user_id`, raise `HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")`.
- **Rationale**: Prevents IDOR and stops attackers from enumerating whether a `job_id` exists in another account.
- **Deduplication & Active Job Limits**: Ensure `JobRepository` queries used for `1 User = 1 Active Job` and `POST /api/jobs` idempotent deduplication require/filter by `user_id` so two users processing the same video URL remain completely isolated.

### 6. Cross-Origin Browser Credentials & Next.js Auth Guard
- **`kizoven-app`**:
  - Add `src/lib/auth-api.ts` (calling `/api/auth/me`, `/api/auth/providers`, `/api/auth/signup`, `/api/auth/login`, `/api/auth/logout` with `credentials: "include"`).
  - Add a client session provider/hook wrapping `(workspace)/layout.tsx` (`AppShell` reads real user summary and active job state from `/api/auth/me` and redirects unauthenticated navigation to `/login?next=<encoded_path>`).
  - Keep `UserAvatarMenu` theme/language/account/logout controls intact, wiring Logout to `POST /api/auth/logout` + clearing local session state + redirecting to `/login`.
  - Update `clipper-api.ts`: pass `credentials: "include"` in `requestJson` and `uploadToUrl` (only for same-origin/local API uploads, NOT external presigned R2 PUT URLs to avoid S3/R2 CORS failure!), pass `{ withCredentials: true }` to `new EventSource(url, { withCredentials: true })`, and ensure video/poster media elements consuming API artifacts set `crossOrigin="use-credentials"` when cross-origin.
  - Update `AuthFormCard.tsx`: support real Email + Password login/signup errors from API, hide Magic Link toggle, and fetch `/api/auth/providers` to enable/disable the Google OAuth button cleanly (navigating browser directly to `${resolveApiBaseUrl()}/api/auth/google/start?next=...`).
  - Update `AuthCallbackView.tsx`: validate active session via `/api/auth/me` instead of a blind `setTimeout` redirect so callback failures surface cleanly.

## Risks / Trade-offs

- **Cross-site cookie behavior on different ports/hosts in local & WireGuard dev** (`http://10.7.0.1:3011` -> `http://10.7.0.1:8000` or `http://localhost:3011` -> `http://localhost:8000`): Cookies on same host (`10.7.0.1` or `localhost`) across different ports ARE sent for `SameSite=Lax`, **provided** frontend hostname matches API hostname (`window.location.hostname`, which `resolveApiBaseUrl()` already uses) and `CORS_ALLOW_ORIGINS` contains exact origins rather than `*`. Mitigation: keep exact origin list in `CORS_ALLOW_ORIGINS` and document host-matching in `README.md`.
- **Presigned R2 direct upload (`PUT`)**: External R2 presigned URLs reject `credentials: "include"` when R2 CORS allows `*`. Mitigation: `clipper-api.ts` sends `credentials: "include"` ONLY on `kizoven-api` endpoints (including `/upload-local`), never on direct external R2 presigned URLs.
- **Test suite impact**: Existing tests in `kizoven-api/tests/test_api.py` call `/api/jobs*` and `/api/probe` unauthenticated. Mitigation: add an authenticated test client fixture in `test_api.py` alongside dedicated unauthenticated `401` and cross-user `404` isolation tests in `tests/test_auth.py`.

## Migration Plan

1. Schema additions (`users`, `auth_identities`, `auth_sessions`, `oauth_states`) use idempotent `CREATE TABLE IF NOT EXISTS` statements on startup inside `init_db()`. No destructive alterations to `jobs` or `job_clips` are required because `user_id` columns and `(user_id, created_at DESC)` indexes already exist.
2. Pre-existing `jobs` rows with `user_id IS NULL` remain in PostgreSQL undisturbed and become unreachable (`404`) through the API.
3. Rollback: Reverting the feature commit disables the auth routes/dependencies without dropping any `jobs` or `job_clips` data.
