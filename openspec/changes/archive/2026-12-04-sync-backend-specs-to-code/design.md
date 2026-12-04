# Design: Sync Backend OpenSpec Specs to Verified Code

## Context

See `proposal.md` for motivation. This is a documentation/specification-only baseline sync inside Kezoven Desk (`openspec/specs/`) with zero changes to runtime code, database schemas, or API contracts in `kezoven-api` (`fa65cd5`).

## Goals / Non-Goals

**Goals:**
- Align requirement names, requirement text, scenarios, and `## Purpose` sections in the five backend specs with the verified behavior already implemented and tested in `kezoven-api`.
- Leave `openspec validate --all --strict` passing (`22/22`) with zero stale `SQLite`, `Groq`, `AssemblyAI`, or `±5s` references.

**Non-Goals:**
- Changing any Python code, PostgreSQL tables, or HTTP/SSE endpoints in `kezoven-api`.
- Introducing new product features or altering `kezoven-app` / `kezoven-web` specifications.

## Decisions

- **Use OpenSpec delta specs + direct `## Purpose` updates**: Requirement renames and requirement text updates flow through standard `RENAMED` / `MODIFIED` delta specs, while stale `## Purpose` headers (which OpenSpec archive preserves by design) are updated directly in `openspec/specs/*/spec.md` during archive/sync.
- **No code rollout order required**: Only markdown specs under Kezoven Desk change.

## Risks / Trade-offs

- **Combined `RENAMED` + `MODIFIED` in the same delta**: If `openspec archive` CLI's deterministic merger rejects merging a renamed+modified requirement automatically, perform the spec sync inline on `openspec/specs/` per `openspec-sync-specs` and archive with `--skip-specs --yes`, then verify with `openspec validate --all --strict`.
