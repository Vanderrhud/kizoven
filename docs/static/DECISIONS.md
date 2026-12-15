# Decisions

> Entry contents must never be edited. Entries may only be moved from Active to Inactive.

## Active

### D-001 — Adopt Project Blueprint

- Date: 2026-12-06
- Decision: Adopt Project Blueprint as Kizoven's documentation system, following the adapted `docs/living/GUIDE.md`.
- Rationale: Keep project documentation minimal, current, and free of duplication while maintaining consistent context for AI-assisted development.

### D-002 — Monorepo with Separate Applications

- Date: Unknown
- Decision: Maintain a monorepo with three separate applications: `kizoven-web`, `kizoven-app`, and `kizoven-api`.
- Rationale: Keep the project organized through a clear separation of responsibilities.

### D-003 — Frontend Technology Stack

- Date: Unknown
- Decision: Use Next.js, React, TypeScript, and Tailwind CSS for both frontend applications.
- Rationale: Unknown.

### D-004 — Backend Technology Stack

- Date: Unknown
- Decision: Use Python, FastAPI, and Pydantic for `kizoven-api`.
- Rationale: Recommended by an AI agent and approved by the project owner.

### D-005 — PostgreSQL Database

- Date: Unknown
- Decision: Use PostgreSQL as Kizoven's database without committing to a specific hosting provider.
- Rationale: Chosen as an alternative to using Supabase.
- Considered alternatives: Supabase.

### D-006 — Modular Video Processing Pipeline

- Date: Unknown
- Decision: Use a modular six-block architecture for the Video Clipper, with independently replaceable processing components.
- Rationale: Improve maintainability and flexibility without hardcoding the entire processing pipeline.

### D-007 — Provider-Agnostic Architecture

- Date: Unknown
- Decision: Maintain provider independence across compute, object storage, speech-to-text, and LLM integrations. Current provider implementations must remain replaceable.
- Rationale: Maintain flexibility in operational costs and provider selection.
- Considered alternatives: AWS for compute and storage; self-hosted LLMs for language model inference.

### D-008 — Adopt OpenSpec for Change-Driven Workflows

- Date: 2026-12-06
- Decision: Use OpenSpec (`openspec/`) alongside Project Blueprint (`D-001`) for structured, change-driven planning and behavioral specs, starting clean from scratch in English with workspace-scoped skills (`.agents/skills/`).
- Rationale: Keep `docs/` minimal for macro product context, architecture, and decisions while using OpenSpec for per-change proposals, deltas, tasks, and verification across compatible workspace agents (such as Antigravity and Codex).
- Boundaries: Do not duplicate macro context or architectural decisions inside `openspec/`; reference `docs/` from `openspec/config.yaml`.

### D-009 — First-Party Session Authentication in `kizoven-api`

- Date: 2026-12-09
- Decision: Implement first-party authentication and session management in `kizoven-api` backed by PostgreSQL (`D-005`) using `HttpOnly` opaque session cookies, starting with Email + Password and env-configured Google OAuth (PKCE), with strict backend API authorization and per-user job ownership enforcement.
- Rationale: Avoids per-MAU vendor lock-in (`D-007`), natively authenticates browser `fetch`, SSE (`EventSource`), and media artifact requests via `HttpOnly` cookies, and keeps users, sessions, jobs, and future credit ledgers inside a single ACID PostgreSQL boundary.
- Considered alternatives: Authentication in `kizoven-app` (Better Auth / Auth.js) with JWT verification in `kizoven-api`; managed authentication SaaS (Clerk / Amazon Cognito).
- Boundaries: Email verification and magic-link login are deferred until an email delivery adapter is configured.

### D-010 — Credit-Only Billing with a Fixed Credit Anchor

- Date: 2026-12-10
- Decision: Bill all Kizoven tools exclusively through prepaid credits, with no subscriptions or hybrid plans. One credit is anchored at USD 0.005 (200 credits = USD 1), and credit amounts are always integers.
- Rationale: A single shared currency lets every current and future tool price its usage consistently, and an integer ledger keeps balances exact inside the PostgreSQL ACID boundary (`D-005`, `D-009`).
- Boundaries: Not yet decided — signup free credit amount, free re-render policy, and micro-transaction packs. Per-tool credit rates are defined in OpenSpec specs, not here.

### D-011 — Auto Clipper-First V1 Release Boundary

- Date: 2026-12-15
- Decision: Scope Kizoven's initial release strictly to Auto Clipper for video sources with intelligible speech (speech-led content and narrated hybrid tutorials/demos whose moments stand on speech). Remove the experimental browser-canvas Image Upscaler from all new-project and marketing surfaces while preserving owner-scoped download access for previously saved browser-local images. Park pure visual-only/silent highlight discovery and server-backed Image/Video Upscaling until after Auto Clipper passes its launch readiness gates.
- Rationale: Delivering one dependable, creator-ready Auto Clipper avoids stalling launch behind a separate visual-only AI discovery pipeline or maintaining an unvalidated secondary tool.
- Considered alternatives: Blocking public launch until speech-led, hybrid, and visual-only/silent discovery all pass automated benchmarks; shipping the lightweight browser-canvas Image Upscaler alongside Auto Clipper.
- Boundaries: Existing user-saved local upscaler images remain readable and downloadable on the original browser/origin; serious Image/Video Upscaling starts only after Auto Clipper passes its launch readiness gates.

### D-012 — Incremental Reconstruction and Single-Executor Pre-Launch Baseline

- Date: 2026-12-15
- Decision: Stabilize and evolve Kizoven incrementally on top of the existing three applications (`D-002`), PostgreSQL database (`D-005`), six modular video processing responsibilities (`D-006`), provider-agnostic boundaries (`D-007`), and credit-only immediate-debit/idempotent-refund ledger (`D-010`). Run a single execution instance with PostgreSQL-backed job leases and attempt-fenced artifact publication during pre-launch founder self-testing (with operator credit grants, uniform 72-hour project retention window, bounded Auto-Export option alongside playable drafts, and free/refunded valid zero-match outcomes), deferring multi-worker fleet expansion and public checkout until real self-testing evidence validates quality and unit economics.
- Rationale: Sequential additive changes deliver a testable, working system at every phase without the multi-month stall and dual-writer overhead of a ground-up platform rewrite.
- Considered alternatives: Full multi-wave platform rewrite with dual-cohort writers and separate worker pools prior to launch; switching immediately to a reserve/capture/release credit model before validating core creator demand.
- Boundaries: Per-phase behavioral contracts, pre-launch bounds, and billing/curation/storage deltas live in OpenSpec (`D-008`), not here.

## Inactive
