# AGENTS.md

## This Project

- Name: Kizoven.
- Cockpit monitor (mode C+A, AI-maintained 1-page summary): [Kokpit Kizoven](https://app.notion.com/p/43c77ea3e81a810b8a63def017912216?pvs=204). Do not sync the archived 8-role Project HQ.
- Product context: `docs/living/PRODUCT.md`.
- Architecture: `docs/living/ARCHITECTURE.md`.
- Stack, setup, and testing: `README.md`.
- Documentation system: `docs/living/GUIDE.md`.

## Source of Truth

- Code and tests are the source of truth for implementation. Do not present planned work as completed.
- Report unverified information as "unknown" rather than making assumptions.

## Decisions

- Discussions and recommendations are not decisions. Only entries in the Active section of `docs/static/DECISIONS.md` or decisions explicitly approved by the owner are authoritative.
- Before working on a new feature or idea, check the Active section. If a conflict exists, stop and inform the owner. Never silently override decisions.

## Documentation

- Follow the documentation rules in `docs/living/GUIDE.md`.
- Do not record status metrics, version numbers, or test results in documentation.

## Documentation Triggers

Before declaring a task complete, check this table and report which documents were updated, or state "none".

| Completed work | Documentation to update |
| --- | --- |
| Changed product behavior or objectives | `PRODUCT.md` / relevant specification |
| Changed components or their relationships | `ARCHITECTURE.md` |
| Selected or changed technology or direction | New entry in `DECISIONS.md` |
| Changed project setup or execution | `README.md` |
| Changed the documentation system | `GUIDE.md` and relevant documentation triggers in `AGENTS.md` |
| Completed a meaningful feature, architecture milestone, or direction change | Refresh 1-page [Kokpit Kizoven](https://app.notion.com/p/43c77ea3e81a810b8a63def017912216?pvs=204) |
| Planned, modified, or archived a feature change | `openspec/changes/` and `openspec/specs/` via OpenSpec CLI |
| Fixed bugs or refactored code without changing documented behavior or architecture | None |

## Work Safety

- Keep changes small and focused. Review status and diff before committing.
- Do not push, merge, deploy, or perform destructive actions without the owner's approval.
- Do not read or expose `.env` files, keys, or credentials.
- Never run destructive database tests against production data.
- Ask for clarification when requirements are ambiguous.

## Rules for This File

- Add a new rule only after the agent makes the same mistake twice.
- Keep each rule to one line. Trim this file if it exceeds one screen.
