# Kizoven — Project Instructions

Kizoven is an existing brownfield SaaS product. The former coordination scaffold is retired and must not be revived as the development workflow. The source of truth is the current repository, verified tests and accepted decisions. Do not present planned behavior as implemented behavior.

## Confirmed decisions versus candidates

Kizoven architecture is **decision-driven**, not assumption-driven:
- **Confirmed** requires explicit user approval or a traceable accepted decision.
- **Candidate** includes any tool, provider or topology merely discussed, recommended, audited, or included in a template.
- **Unknown** means not verified against active configuration, code or live infrastructure. Report it as unknown.

Confirmed service choices: E2B for compute, Deepgram for speech-to-text, Gemini for curation. This does not imply a chosen cloud host.
The hosting platform for the backend and PostgreSQL is **not yet chosen**. AWS, RDS and Cloudflare are options, not deployment decisions. Separate development and production environments are desired, but their architecture remains undecided.

Architecture work must remain provider-neutral unless the current task explicitly requests provider-specific evaluation or a traceable accepted decision establishes the provider. Preserve the distinction between repository evidence, live verification, recommendation and approved architecture. Do not transform a discussion, archived audit, OpenSpec proposal, or AWS-specific tool guidance into user approval.

AWS Agent Toolkit instructions, if preserved, belong in `docs/agent-guides/AWS_AGENT_TOOLKIT.md` and apply **only** to expressly authorized AWS-specific tasks. Do not load them for general software development; their presence does not designate AWS as the hosting platform.

## Repository orientation
- Review relevant files before proposing or changing behavior.
- Main components include kizoven-api/, kizoven-app/, kizoven-web/, docs/, and openspec/.
- Consult docs/SYSTEM_ARCHITECTURE.md, docs/API_CONTRACTS.md, docs/PRODUCT_VISION.md, docs/DECISIONS.md and applicable OpenSpec documents when relevant. Verify actual file availability and freshness.
- Preserve approved normative requirements; document implementation gaps rather than quietly rewriting requirements to agree with code.

## Engineering rules (all coding agents)
- Keep each task focused; prefer incremental changes over unrelated refactors.
- Use a task-specific branch or Git worktree for changes. Never share an active working tree between concurrent coding agents.
- Inspect git status and diff before committing. Do not overwrite uncommitted human work.
- Provide concrete changed-file references, test results, and any untested assumptions.
- Do not merge, push, deploy, migrate production data, or perform destructive actions without explicit human approval.
- Never read or disclose .env secrets, authentication files or production credentials unless a narrowly scoped, authorized task requires them.
- No recursive planning or delegation loops. Ask for a decision only when required.

## Hermes Kanban workers only
The rules in this section apply only to workers running a Hermes Kanban task. Codex, Claude Code, and all other coding tools must ignore this entire section unless explicitly operating as such a worker.

- Respect the assigned task and pinned workspace; inspect task context and prior attempts.
- For modifications made by kizoven-builder or kizoven-librarian, run appropriate local checks, then call kanban_request_review with reviewer="kizoven-verifier". Include change evidence and tests in the handoff. Do not bypass review using kanban_complete.
- kizoven-verifier independently checks the candidate. On PASS, call kanban_complete with evidence. On a fixable FAIL, call kanban_request_changes with specific findings; do not create a separate review card. On an external blocker or after two failed review cycles, stop and escalate rather than loop indefinitely.
- For read-only discovery or audit tasks, provide evidence and call kanban_complete without forcing review.
- Use kanban_block only for genuine blockers, not ordinary reviewer feedback.
- kizoven-architect designs substantial changes when needed, but is not required for every small fix.
- kizoven-librarian maintains Current State, approved Decisions and Planned State separately. Documentation updates follow verified change evidence; never treat finished code work as automatically documented.
- The automatic creation of follow-up Librarian cards is not yet implemented. Do not claim an automatic trigger exists.
