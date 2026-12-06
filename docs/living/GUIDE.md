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

Research documents require an expiration date. Inbox entries are reviewed whenever a feature is completed. The inbox and research template themselves do not expire.

## Documentation Map

| Document | Type | Question Answered |
| --- | --- | --- |
| `README.md` | Living | What is the project, what is its stack, and how is it run? |
| `AGENTS.md` | Living | What rules must agents follow? Includes documentation update triggers. |
| `docs/living/GUIDE.md` | Living | How does this documentation system work, and why? |
| `docs/living/PRODUCT.md` | Living | Who is the product for, what problem does it solve, and what is intentionally excluded? |
| `docs/living/ARCHITECTURE.md` | Living | What components exist, and how do they interact? |
| `docs/static/DECISIONS.md` | Static | Why was a decision made, and when did it change? |
| `docs/temporary/INBOX.md` | Temporary | What ideas or findings have not been addressed? |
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
