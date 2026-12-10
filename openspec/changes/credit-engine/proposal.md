# Proposal

## Why

Kizoven bills every tool through prepaid credits (`D-010`), but the product has no real credit system: the sidebar and `/billing` page show hardcoded mock numbers (`240 / 300`), and Video Clipper jobs run for free. Without an exact, auditable ledger, the Video Clipper cannot be offered to real users and future tools have no shared billing foundation.

## What Changes

- Add per-user credit accounts with an integer balance and an append-only credit ledger in PostgreSQL (`D-005`, `D-009`), with idempotent atomic debit, refund, and grant operations.
- Charge Video Clipper usage by component, using rates held in server configuration (not hardcoded in logic):
  - **Analysis** (Blocks 1-3): per started minute of source duration, charged once Block 1 has measured the duration and before Block 2 (speech-to-text) starts.
  - **Render**: per selected clip, by output resolution (`720p` or `1080p`), charged when clip rendering starts (Review Mode clip selection, or automatically after analysis in Auto Mode).
  - **Re-render**: charged per clip at the normal render rate until a re-render policy is decided.
- Refund automatically (ACID, idempotent) when a charged stage fails or is cancelled before it produces its output.
- Block work that cannot be paid for: reject with `402 Payment Required` and a stable `insufficient_credits` error code, without partial charges.
- Expose authenticated billing endpoints for the current balance, the active rates, and the paginated ledger.
- Add an operator-only CLI to grant credits manually, so preview and early users can be funded before any payment gateway exists.
- Replace the mocked credit numbers in `kizoven-app` (sidebar, avatar menu, `/billing`) with live balance and ledger history, and show the credit cost before a user confirms clip rendering.

**Not in scope** (still undecided or parked): signup free credits, free re-render policy, micro-transaction packs, payment gateway top-ups (Stage 5), email verification (Stage 3), and any subscription or monthly-limit concept.

## Capabilities

### New Capabilities
- `credit-billing`: Credit accounts, the append-only ledger, atomic debit/refund/grant semantics, Video Clipper component charging and refunds, insufficient-credit rejection, and the authenticated billing read API and UI.

### Modified Capabilities

None. Existing capability requirements are unchanged; job gating is expressed inside `credit-billing`.

## Impact

- `kizoven-api`: new billing module (store, routes, pricing), additive PostgreSQL tables created idempotently at startup, new settings for credit rates, hooks in the job runner and job routes (`enqueue`, `select-clips`, `rerender`), operator grant CLI, tests.
- `kizoven-app`: billing API client, `workspace-adapter` summary, `AppShell` and avatar menu credit display, `BillingWorkspace`, clip-selection cost confirmation, `messages/en.json`, tests.
- Docs: `DECISIONS.md` (`D-010`, already added), `ARCHITECTURE.md` (new billing component), `README.md` (new env vars and grant CLI). `CREDITS.md` is deferred until the open pricing decisions are final.
