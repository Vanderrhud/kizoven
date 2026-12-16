# Proposal

## Why

Phase 1b closes the gap between the Privacy Policy's promise of permanent workspace erasure and `DELETE /api/account`, which currently disables sign-in and preserves the account, email reservation, and projects. Account deletion must coordinate with job processing and storage so workers cannot recreate data after erasure and storage failures can be recovered after sign-out.

## What Changes

- **BREAKING** Replace soft deactivation with permanent account deletion using the existing authenticated, origin-checked endpoint and exact `{"confirmation":"DELETE"}` payload. Replace `deactivated` with `deleted` and `cleanup_pending` response fields.
- Reject deletion with `409 Conflict` while any job owned by the caller is queued or has live processing, artifact writes, or billing settlement. A paused Review Mode job is eligible once its worker has drained.
- Erase owned jobs and their dependent rows, the user, all identities and sessions, and all credit records in one PostgreSQL transaction. Release the email and Google subject for normal registration with a new user ID and an empty workspace.
- Commit durable, job-scoped storage cleanup work with database erasure. Delete local workspaces and R2 objects, verify completion, and retry failures across restarts. Return `200 OK` when cleanup is complete or `202 Accepted` when it is pending. Both responses clear both auth cookies.
- Update the account danger zone, provide actionable conflict feedback, and clear the deleted user's saved upscaler assets on the requesting browser and origin before redirecting to `/login`.
- Keep this phase focused on account erasure. General retention scheduling, upload sealing and redesign, worker lease redesign, and automatic bulk erasure of previously deactivated accounts are separate work.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `account-management` — permanent self-service deletion, active-work protection, storage cleanup completion and recovery, and browser behavior.
- `credit-billing` — permit the credit ledger cascade exclusively during permanent account erasure and preserve append-only billing otherwise.

## Impact

- `kizoven-api` account and auth repositories, job admission and runner lifecycle, storage adapters, API lifespan, and PostgreSQL schema initialization for durable cleanup work.
- `kizoven-app` account client, account workspace, English messages, and saved upscaler store.
- `kizoven-web/messages/en.json` already promises permanent erasure of associated workspace records under `privacy.s3Body`. Phase 1b implements that clause. The separate automatic retention clause is outside this change.
- Implementation verification covers PostgreSQL, local disk, R2 behavior, and frontend integration. Implementation also updates the account and storage flow in `docs/living/ARCHITECTURE.md`.
