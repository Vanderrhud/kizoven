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

## Inactive
