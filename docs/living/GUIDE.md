# Documentation System Guide

## Purpose

This system keeps Kizoven's documentation minimal, current, and free of duplication. No document should exist merely for the sake of process.

## Principles

- Document only what cannot be derived from the code.
- Each document answers one question.
- Each fact belongs in one place. Other documents link to it.
- A document's type is determined by its location.

## Three Types of Documentation

The defining question: "If the code changes tomorrow, will this document become inaccurate?"

| Type | Answer | Location | Rule |
| --- | --- | --- | --- |
| Living | Yes | `docs/living/`, `README.md`, `AGENTS.md` | Updated alongside the code. Kept to a minimum. |
| Static | No, because it records the past | `docs/static/` | Entry contents must not be edited. |
| Temporary | Useful only until the work is completed | `docs/temporary/` | Has an expiration date, after which it is deleted or relocated. |

Research documents require an expiration date. The research template does not expire.

## Project Coordination

[Kokpit Kizoven](https://app.notion.com/p/43c77ea3e81a810b8a63def017912216?pvs=204) is the single-page, human-readable status and focus monitor (mode C+A). AI agents maintain it only when real implementation or direction changes land; the founder does not manually maintain Notion trackers. The older 8-role [Project HQ](https://app.notion.com/p/43a77ea3e81a819c949cd95440696a4f) and its databases are kept as a passive archive and must not be synced.

Keep product, architecture, and engineering documentation in this repository and OpenSpec. The [legacy inbox](../temporary/INBOX.md) and [reconstruction tracker](../temporary/research/production-architecture-rethink.md) remain temporary references; preserve the tracker's [technical findings](../temporary/research/production-architecture-rethink.md#3-consolidated-verified-code--copy-defects-maincafe65b), [guardrails](../temporary/research/production-architecture-rethink.md#4-retained-technical-contracts--guardrails-consolidated-from-codex-audits), and architecture status map until no longer needed.

## Documentation Map

| Document | Type | Question Answered |
| --- | --- | --- |
| `README.md` | Living | What is the project, what is its stack, and how is it run? |
| `AGENTS.md` | Living | What rules must agents follow? Includes documentation update triggers. |
| `docs/living/GUIDE.md` | Living | How does this documentation system work, and why? |
| `docs/living/PRODUCT.md` | Living | Who is the product for, what problem does it solve, and what is intentionally excluded? |
| `docs/living/ARCHITECTURE.md` | Living | What components exist, and how do they interact? |
| `docs/static/DECISIONS.md` | Static | Why was a decision made, and when did it change? |
| `docs/temporary/INBOX.md` | Temporary | Legacy backlog reference (archived; not actively maintained). |
| `docs/temporary/research/` | Temporary | What supporting research is currently in use? |
| `openspec/` | Living / Change-driven | What changes are planned, and what behavioral specs govern implemented capabilities? |

Schemas, routes, technology stacks, API contracts, and QA intentionally have no dedicated documents. They can be derived from the code, dependency files, or tests. Duplicating them creates unnecessary maintenance. Per-change proposals, deltas, and capability specs live in `openspec/` (see `D-008` in [DECISIONS.md](../static/DECISIONS.md)).

## Changing Decisions

1. Do not edit existing entries or archived content.
2. Create a new entry in the Active section of `DECISIONS.md`, explaining the new decision and why it changed.
3. Move the previous entry to Inactive and append a single "Superseded by D-xxx" line. Preserve its original content.
4. Update living documents to reflect the new decision.

Living documents always describe the current state. `DECISIONS.md` records why and when it changed.

## Adding New Documents

Add documents only when a genuine need arises.

1. Record the rationale as a new entry in `DECISIONS.md`.
2. Determine the document type using the defining question and place it in the appropriate directory.
3. Add a row to the documentation trigger table in `AGENTS.md`. Without a trigger, the new document will become outdated.

Documents commonly introduced after a project goes live:

| Document | Type | When Needed |
| --- | --- | --- |
| `RUNBOOK.md` | Living | Production incidents may require intervention |
| Incident report | Static | The first incident occurs |
| `CHANGELOG.md` | Static | Real users need to be informed of changes |
| `API.md` | Living | External parties consume the API |
| `OPERATIONS.md` | Living | Backups, access, and costs require management |

Secrets, including keys, credentials, and user data, must never appear in documentation. Documents may only indicate their locations.
