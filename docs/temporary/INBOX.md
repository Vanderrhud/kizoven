# Inbox

> A holding area for ideas and findings. Neither decisions nor plans. Review whenever a feature is completed.

## New

### P1 — State Integrity, Concurrency & Resource Leaks


### P2 — Media Pipeline Edge Cases


### Parked — Frontend / UI


### Parked — Product, Auth & Infrastructure

- 2026-12-10 — [Stage 1] Account Management: move `/account` profile & notification preferences from localStorage to PostgreSQL, add password change, active session list + revoke-all, and soft-deactivate Delete Account (zero dependency on credit pricing or production domain).
- 2026-12-10 — [Stage 2] Credit Engine & Video Clipper Billing: implement `credit_accounts` + append-only `credit_ledger` and Video Clipper component billing + live `/billing` UI (parked; open items still TBD before locking D-010/CREDITS.md: signup free credit amount, free re-render policy; finalized direction so far: 100% credit-only, $0.005/credit anchor, and component formula 7 cr/min + 3/4 cr per clip with Review split charge & ACID refunds).
- 2026-12-10 — [Stage 3] Google OAuth Activation & Anti-Abuse: activate Google OAuth credentials (test on preview `dev.kizoven.com` first, migrate to production domain later) and evaluate Email Verification adapter before opening signup grants to public users.
- 2026-12-10 — [Stage 4] Production Hosting, Domain & Media Proxy: evaluate hosting providers, production domain (`kizoven.com` / `app.kizoven.com`), deployment topology, dedicated `YTDLP_PROXY` for live SaaS launch, and multi-worker `startup_recover` leases/heartbeat renewal once multi-worker topology is defined.
- 2026-12-10 — [Stage 5] Payment Gateway & Public Launch: finalize top-up packs (including whether to offer micro-transaction packs like QRIS Rp10k) and integrate payment gateway webhooks into `payg_balance` (R2 storage retention add-ons and AI GPU Image Upscaler stay post-launch).
- 2026-12-06 — Verify project setup, build, and testing instructions in a clean development environment.
- 2026-12-06 — Evaluate Image Upscaler architecture.

## Ready







## In Progress





## Done





## Blocked
