# Decisions

> Entry contents must never be edited. Entries may only be moved from Active to Inactive.

## Active

### D-001 — Adopt Project Blueprint

- Date: 2026-12-06
- Decision: Adopt Project Blueprint as Kizoven's documentation system, following the adapted `docs/living/GUIDE.md`.
- Rationale: Keep project documentation minimal, current, and free of duplication while maintaining consistent context for AI-assisted development.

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

### D-013 — Additive 6-Block Stabilization Without Unapproved Product Caps

- Date: 2026-12-20
- Decision: Stabilize Kizoven incrementally on top of the existing three applications (`D-002`), PostgreSQL database (`D-005`), six modular video processing blocks (`D-006`), provider-agnostic boundaries (`D-007`), credit-only immediate-debit/idempotent-refund ledger (`D-010`), default `process_mode = "auto"` with existing presets (`angle_preset`, `framing_mode`, `subtitle_preset`, `720p`/`1080p`), and existing codebase duration bounds (`10s–10800s`) without adding unapproved product caps. Focus core backend stabilization on PostgreSQL job leases (`lease_token`, `lease_expires_at`) with heartbeat and expiry-only recovery, attempt-scoped artifact staging and fenced publication, full-duration credit preflight when source duration is known before analysis, audio track locking from Ingestor through Clip Fetcher, local upload anti-collision, Renderer audio-stream verification and independent per-clip manifest publication, honest `1080p` export guarding and inward-trim raw clip reuse, Curator proportional clip scaling (`explicit_clip_range`), and persistent draft Quick-Fix overrides in `job_clips` with optimistic concurrency (`expected_head_revision_id`) and unified editor/renderer word boundary intersection.
- Rationale: `D-012` bundled unapproved pre-launch product caps and deferred lifecycle commitments (72-hour automatic deletion, bounded Auto-Export limits, and zero-match free outcomes) alongside core infrastructure stabilization. Separating approved reliability fixes from unapproved caps keeps active architecture decisions authoritative while delivering verifiable stability improvements incrementally.
- Considered alternatives: Retaining `D-012` with unapproved intake, Auto-Export, trim, and retention caps; performing a ground-up platform rewrite.
- Boundaries: Parked and not active locked requirements — 72-hour automatic deletion scheduling, `no_matches` zero-clip free outcomes, V1 feature-exclusion removals, commercial credit rates (current environment rates remain development settings), and auto-retry versus fail-on-expiry policy (retain current fail-and-refund on expired lease). Rejected as active commitments — strict 60-minute / 1 GiB / daily discovery intake caps, Auto-Export `3 of 5` cap, Quick-Fix `±3s` per-edge trim cap, and hard `max_clips = 5` default forcing. Per-change behavioral contracts live in OpenSpec (`D-008`), not here.

### D-014 — Platform and Tool Module Boundary

- Date: 2026-12-22
- Decision: Organize `kizoven-api` into `app/platform/*` (shared identity, credit ledger, storage, workspace, LLM adapter, and Postgres work primitives) and `app/tools/<tool>/*` (one package per tool, starting with `clipper`). Platform code never imports tool code. Tools plug into platform through a `ToolRegistry` that supplies routers, credit rate catalogs, and user-data erasure hooks that run inside the platform's account-deletion transaction. `Settings` stays one flat class in `app/platform/config.py` until a second tool exists. E2B compute and the `JobRepository` stay with the Clipper tool; generic versions are extracted only when a second tool needs them.
- Rationale: Prepare for additional tools (`D-011`) without a rewrite, keep `D-006` six-block pipeline inside the Clipper tool, and have automated tests enforce the boundary instead of relying on convention. Preserves API URLs, JSON contracts, and PostgreSQL tables.
- Considered alternatives: Event-based asynchronous account erasure (risks orphaned data); splitting `Settings` per tool now; designing generic compute and repository abstractions before a second consumer exists.
- Boundaries: Building or releasing a second tool remains parked under `D-011`. Per-change behavior lives in OpenSpec (`D-008`).

### D-015 — Backend-Only Reset Pending Clean-Slate Frontend Rebuild

- Date: 2026-12-25
- Decision: Remove `kizoven-app/`, `kizoven-web/`, and all legacy frontend design documents from the repository, leaving `kizoven-api/` as the sole active application until a new frontend is designed and built from scratch.
- Rationale: Eliminates accumulated frontend complexity and stale design artifacts so the next frontend can start from a completely clean slate on top of the stabilized backend.
- Boundaries: Frontend stack, application topology, and visual design are intentionally undecided until the new frontend build begins.

## Inactive

### D-002 — Monorepo with Separate Applications

- Date: Unknown
- Decision: Maintain a monorepo with three separate applications: `kizoven-web`, `kizoven-app`, and `kizoven-api`.
- Rationale: Keep the project organized through a clear separation of responsibilities.
- Superseded by D-015.

### D-003 — Frontend Technology Stack

- Date: Unknown
- Decision: Use Next.js, React, TypeScript, and Tailwind CSS for both frontend applications.
- Rationale: Unknown.
- Superseded by D-015.

### D-012 — Incremental Reconstruction and Single-Executor Pre-Launch Baseline

- Date: 2026-12-15
- Decision: Stabilize and evolve Kizoven incrementally on top of the existing three applications (`D-002`), PostgreSQL database (`D-005`), six modular video processing responsibilities (`D-006`), provider-agnostic boundaries (`D-007`), and credit-only immediate-debit/idempotent-refund ledger (`D-010`). Run a single execution instance with PostgreSQL-backed job leases and attempt-fenced artifact publication during pre-launch founder self-testing (with operator credit grants, uniform 72-hour project retention window, bounded Auto-Export option alongside playable drafts, and free/refunded valid zero-match outcomes), deferring multi-worker fleet expansion and public checkout until real self-testing evidence validates quality and unit economics.
- Rationale: Sequential additive changes deliver a testable, working system at every phase without the multi-month stall and dual-writer overhead of a ground-up platform rewrite.
- Considered alternatives: Full multi-wave platform rewrite with dual-cohort writers and separate worker pools prior to launch; switching immediately to a reserve/capture/release credit model before validating core creator demand.
- Boundaries: Per-phase behavioral contracts, pre-launch bounds, and billing/curation/storage deltas live in OpenSpec (`D-008`), not here.
- Superseded by D-013.
