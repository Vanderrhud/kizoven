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

## Independence from agent-specific tools
This repository defines Kizoven engineering rules, not the operating procedure of any particular agent. Hermes Kanban, Codex, Claude Code, and other coding tools may implement these rules using their own execution and review mechanisms. No agent is required to join or install another agent's team configuration to work on Kizoven.
