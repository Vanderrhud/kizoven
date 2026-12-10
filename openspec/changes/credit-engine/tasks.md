# Tasks

## 1. Billing Store and Pricing (kizoven-api)

- [ ] 1.1 Add `app/billing/store.py` with idempotent table creation for `credit_accounts` and `credit_ledger`, plus atomic `get_balance`, `debit`, `refund`, `grant` honoring idempotency keys; verify with unit tests for lazy zero account, exact balance == ledger sum, insufficient debit, duplicate key, and a concurrent-debit test that can never go negative.
- [ ] 1.2 Add `app/billing/pricing.py` and rate settings in `app/config.py` (`CREDIT_ANALYSIS_PER_MINUTE=7`, `CREDIT_RENDER_720P=3`, `CREDIT_RENDER_1080P=4`) validated as positive integers; verify with tests for `ceil` minute rounding (e.g. 125 s → 3 minutes), per-resolution cost, and startup failure on invalid overrides.
- [ ] 1.3 Add `python -m app.billing.grant` operator CLI; verify with tests for success, unknown email, and non-positive amount.

## 2. Billing API (kizoven-api)

- [ ] 2.1 Add `GET /api/billing/balance` (balance + rates) and `GET /api/billing/ledger` (cursor-paginated, newest-first, bounded `limit`) in `app/billing/routes.py` mounted in `app/main.py`; verify with tests for ownership isolation, pagination, and `401` without a session.
- [ ] 2.2 Add `InsufficientCreditsError` mapped to `402` with stable code `insufficient_credits`; verify through route tests on enqueue, run, run-all, select-clips, and rerender.

## 3. Job Gating, Charging, and Refunds (kizoven-api)

- [ ] 3.1 Add the `402` preflight (balance ≥ analysis rate) to `enqueue` and run endpoints; verify an empty-balance user starts nothing.
- [ ] 3.2 Charge analysis in `JobRunner` at the Block 1 → Block 2 boundary from `01_meta.json` duration (once per job, idempotent), failing the job with `insufficient_credits` or on invalid duration without charge; verify in Auto, Review, retry, and recovery paths.
- [ ] 3.3 Charge render atomically per selected clip at Review Mode selection and at the Auto Mode analysis-to-render transition, and charge re-render in `request_clip_rerender`; verify all-or-nothing debit, unchanged selection/clip state on `402`, and per-clip ledger entries.
- [ ] 3.4 Refund analysis and per-clip render charges on failure, cancellation, and `startup_recover`, exactly once; verify with failure-injection tests including a repeated recovery run.
- [ ] 3.5 Run the full `kizoven-api` test suite and confirm no regression.

## 4. Frontend (kizoven-app)

- [ ] 4.1 Add `src/lib/billing-api.ts` (balance, rates, ledger, `402` handling) and replace the mocked credit values in `workspace-adapter.ts`, `AppShell`, and the avatar menu with the live balance; verify with unit tests and `npm run check`.
- [ ] 4.2 Rework `BillingWorkspace.tsx` to show the live balance and ledger history with empty/error states, remove mocked plan and monthly-limit content, and state that purchasing is not yet available; update `messages/en.json`; verify with `npm run check` (including `copy:check` and `prose:check`).
- [ ] 4.3 Show total render credit cost on the Review Mode confirm action and an insufficient-credits state linking to `/billing`; verify with unit tests and Playwright desktop and `375px` mobile screenshots.

## 5. Docs and Integration

- [ ] 5.1 Update `docs/living/ARCHITECTURE.md` (billing component) and `README.md` (credit env vars and grant CLI); verify the documented grant command runs as written.
- [ ] 5.2 End-to-end check on a preview database copy: grant credits, run a job in Review Mode, confirm ledger charges, force a failure to confirm refund, and confirm `402` at zero balance.

## Workflow follow-up

- Archive the change with `openspec archive`, validate with `openspec validate --specs --strict`, and commit locally (no push).
