# Design

## Context

- `kizoven-api` already owns users and sessions in PostgreSQL (`D-009`) via `app/auth/store.py`, which creates its tables idempotently at startup. Jobs, blocks, queue, and clips live in `app/storage/db.py`; `JobRunner` (`app/orchestrator/runner.py`) executes the six blocks and supports Auto and Review Mode.
- Job routes (`enqueue`, `run`, `run-all`, `select-clips`, `rerender`) are owner-scoped via `get_current_user`.
- The frontend shows hardcoded credits (`creditsRemaining: 240`) from `workspace-adapter.ts`; `BillingWorkspace.tsx` shows plan, monthly-limit, and usage presentation that does not exist in the backend.
- Product rationale and the credit anchor (`D-010`) are not restated here. Rates are specified as configuration, not as decisions.

## Goals / Non-Goals

**Goals:**
- Exact integer accounting that cannot drift, double-charge, or double-refund, even with concurrent requests and crash recovery.
- A small billing module that other tools can reuse by calling `debit`, `refund`, `grant` with an idempotency key.

**Non-Goals:**
- Signup grants, free re-render rules, micro-transaction packs, payment gateway, subscriptions, expiry of credits, and admin web UI.
- Retroactive charging of jobs created before this change.

## Decisions

1. **Balance row plus append-only ledger, one transaction.** `credit_accounts(user_id PK, balance BIGINT CHECK (balance >= 0), updated_at)` and `credit_ledger(id, user_id, entry_type, amount, balance_after, reason, job_id, clip_id, idempotency_key UNIQUE, created_at)`. A debit is `UPDATE credit_accounts SET balance = balance - :n WHERE user_id = :u AND balance >= :n RETURNING balance` followed by the ledger insert in the same transaction; zero rows means insufficient credits. The row lock serializes concurrent debits. *Alternative:* derive balance by summing the ledger on read — rejected as slow and harder to constrain.
2. **Idempotency via `idempotency_key`.** Keys are deterministic: `analysis:{job_id}`, `render:{job_id}:{clip_id}:{attempt}`, `refund:{charge_idempotency_key}`. Inserting an existing key returns the stored entry without touching the balance (`INSERT ... ON CONFLICT DO NOTHING`, then read). Refund keys derive from the charge key, so one charge can be refunded at most once.
3. **Charge points are runner-level, not route-level.** Analysis is charged in `JobRunner` at the Block 1 → Block 2 boundary, using the duration from `01_meta.json`, so Auto, Review, retry, and queue paths share one code path. Render is charged when clips enter rendering (`select_clips_and_prepare` for Review Mode; the analysis-to-render transition for Auto Mode); re-render is charged in `request_clip_rerender`. Routes only add the cheap preflight and map `InsufficientCreditsError` to `402`.
4. **Pricing as a pure module.** `app/billing/pricing.py` exposes `analysis_cost(duration_sec)`, `render_cost(resolution)`, built from validated settings (`CREDIT_ANALYSIS_PER_MINUTE`, `CREDIT_RENDER_720P`, `CREDIT_RENDER_1080P`). `rerender_cost()` delegates to `render_cost()` so the future re-render policy is a one-function change.
5. **Refunds from the runner's terminal paths.** Failure, cancellation, and `startup_recover` call `refund_for_job(job_id, stage)`, which refunds only charges that have no matching refund key and whose output was not completed. Per-clip refunds trigger when a clip ends `failed` or `cancelled`.
6. **Tables created at startup, idempotently** (same pattern as `auth/store.py`); no migration framework is introduced.
7. **Operator grant as a CLI** (`python -m app.billing.grant --email --credits --reason`), writing a `grant` ledger entry. No HTTP grant endpoint exists, so there is no privilege-escalation surface.
8. **Frontend reads, never computes.** The app displays server-provided balance, rates, and ledger; the pre-confirm total is `selected clips × rate` from the `rates` payload, and the server remains authoritative (`402` handled gracefully).

## Risks / Trade-offs

- [Ingest cost is unrecoverable when credits run out after Block 1] → The `402` preflight requires at least one minute of analysis credits before download starts; the residual bandwidth cost is accepted.
- [A crash between debit and refund] → Recovery refunds unfinished charges idempotently on startup; the ledger keeps the full audit trail.
- [Rounding up to started minutes slightly overcharges short remainders] → Chosen for simplicity and predictable cost; rate or rounding can be tuned later through `analysis_cost()` only.
- [Auto Mode can fail after analysis if render credits are missing] → The analysis charge is retained (the work was done); the user can top up and re-run clip selection. Surfaced with the `insufficient_credits` code so the UI can explain it.
- [Default rates in settings look like a decision] → Defaults are the owner-approved working values from the credit economics review and are overridable per environment; they are not written to `DECISIONS.md`.

## Migration Plan

1. Deploy with new tables auto-created; existing users get lazy zero-balance accounts.
2. Operator grants credits to existing users with the CLI before enabling charges for them (preview first).
3. Rollback: revert the code; the two additive tables can remain unused.

## Open Questions

- None blocking. Signup grant, free re-render, and micro-transaction packs remain owner decisions and will each arrive as their own change.
