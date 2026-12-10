# Tasks

## 1. Backend Persistence & Auth Session Metadata (`kizoven-api`)

- [ ] 1.1 Extend `AuthRepository.init_db()` and data models in `kizoven-api/app/auth/store.py` idempotently with `users.notify_job_finished`, `users.notify_product_updates`, `users.deactivated_at`, `auth_sessions.user_agent`, and `auth_sessions.ip_address`, plus additive `AuthenticatedUser` fields (`notify_job_finished`, `notify_product_updates`, `has_password`, `created_at`, `updated_at`), and verify `pytest tests/test_auth.py` passes on both fresh and pre-existing tables.
- [ ] 1.2 Add sanitized client metadata (`user_agent` truncated to 512 chars, `ip_address` from `X-Forwarded-For` or peer address) to `AuthRepository.create_session()` across `/api/auth/signup`, `/api/auth/login`, and `/api/auth/google/callback`, plus repository methods for updating profile/preferences, rotating `'email'` passwords, listing/revoking active sessions, and atomically soft-deactivating users (`deactivated_at`, `is_active = FALSE`, revoking sessions), verified with unit/repository tests in `kizoven-api/tests/test_account.py`.

## 2. Backend Account API & Documentation (`kizoven-api`)

- [ ] 2.1 Add `get_current_session_context` in `kizoven-api/app/auth/dependencies.py` (enforcing active session lookup and cookie CSRF origin guard) and create `kizoven-api/app/auth/account_routes.py` (`GET /api/account`, `PATCH /api/account/profile`, `POST /api/account/password`, `GET /api/account/sessions`, `DELETE /api/account/sessions/{session_id}`, `POST /api/account/sessions/revoke-all`, `DELETE /api/account`), mounting it in `kizoven-api/app/main.py` and verifying FastAPI route registration and OpenAPI schema.
- [ ] 2.2 Add comprehensive API integration tests in `kizoven-api/tests/test_account.py` covering profile & notification persistence, invalid payloads (`400`/`422`), password change (correct, wrong current `400`, OAuth-only `400`, weak/unchanged password, peer-session revocation with current session preserved), active session listing/single-revoke/`revoke-all` cookie clearing, soft deactivation (`DELETE` confirmation enforcement + post-deactivation `401`/login/OAuth blocks + preserved job/clip rows), and CSRF origin checks; verify full `pytest` suite passes cleanly.
- [ ] 2.3 Update `docs/living/ARCHITECTURE.md` to document PostgreSQL-backed account preferences, `/api/account/*` component responsibility, and removal of browser `localStorage` account preferences; verify `git diff docs/living/ARCHITECTURE.md` complies with `docs/living/GUIDE.md`.

## 3. Frontend Account Client & Workspace Wiring (`kizoven-app`)

- [ ] 3.1 Extend `AuthUser` and `WorkspaceSessionSummary` in `kizoven-app/src/lib/auth-api.ts` and `kizoven-app/src/lib/workspace-adapter.ts`, create `kizoven-app/src/lib/account-api.ts` (`fetchAccountProfile`, `updateAccountProfile`, `changeAccountPassword`, `fetchAccountSessions`, `revokeAccountSession`, `revokeAllAccountSessions`, `deactivateAccount`), and add `updateAuthenticatedUser` / local session clearing helpers to `kizoven-app/src/components/auth/AuthSessionProvider.tsx`; verify TypeScript compilation passes.
- [ ] 3.2 Update `kizoven-app/src/components/account/AccountWorkspace.tsx` and `kizoven-app/messages/en.json` to remove `kizoven.account.prefs.v1` `localStorage` persistence, wire profile and notification switches to PostgreSQL with immediate `AuthSessionProvider` header/avatar sync, add Change Password form (`has_password: true` vs OAuth-only note), render live active sessions with individual revoke and `revoke-all` -> `/login`, and wire typed `"DELETE"` confirmation to `DELETE /api/account` -> `/login` while keeping single-layer `studio-surface` card hierarchy.
- [ ] 3.3 Update and run `kizoven-app` unit/UI tests, `npm run lint`, and `npm run build` to verify all TypeScript types, component logic, and production standalone bundle succeed cleanly.

## 4. End-to-End Verification & Visual Inspection

- [ ] 4.1 Verify live `/api/auth/*` and `/api/account/*` flows end-to-end across running local/preview services and inspect `/account` screenshots at both desktop (`1440x900`) and mobile (`375x812`) viewports via Playwright to confirm contrast, proportions, single-layer card hierarchy, and clean session/password/danger-zone states without console errors.
- [ ] 4.2 Confirm `openspec validate account-management --strict` passes cleanly before finalizing implementation and archiving.

## Workflow follow-up

- Archive the change via `openspec archive account-management` (followed by local `git commit` per workspace rules) once implementation and verification pass.
