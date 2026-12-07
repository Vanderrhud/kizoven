# Tasks

## 1. Provider-Agnostic LLM Adapter Layer

- [x] 1.1 Create `kizoven-api/app/llm/__init__.py` and `kizoven-api/app/llm/adapter.py` implementing `LLMTarget`, `LLMJsonResponse`, `LLMConfigurationError`, `LLMProviderClient`, `GeminiLLMClient`, `OpenAICompatLLMClient`, `parse_llm_chain`, and `ResilientLLMRouter`; verify with dedicated unit tests in `kizoven-api/tests/test_llm_adapter.py`.

## 2. Config, Curator, & Sandbox Integration

- [x] 2.1 Add `curator_llm_chain`, `curator_attempt_timeout_sec`, `curator_retries_per_target`, and `openai_compat_*` settings in `kizoven-api/app/config.py` and document them in `kizoven-api/.env.example`.
- [x] 2.2 Refactor `LiveCuratorAdapter` in `kizoven-api/app/blocks/curator.py` to delegate LLM calls to `ResilientLLMRouter` with sticky `preferred_target` reuse and accurate `provider`/`model` telemetry, and verify with unit tests in `kizoven-api/tests/test_curator.py`.
- [x] 2.3 Forward `CURATOR_LLM_CHAIN`, `CURATOR_ATTEMPT_TIMEOUT_SEC`, `CURATOR_RETRIES_PER_TARGET`, `CURATOR_TIMEOUT_SEC`, and `OPENAI_COMPAT_*` in `E2BSandboxComputeAdapter._build_sandbox_envs` (`kizoven-api/app/compute/adapter.py`).

## 3. Documentation & Integration Verification

- [x] 3.1 Register `kizoven-api/app/llm/` in `docs/living/ARCHITECTURE.md` and remove the resolved Block 3 resilience item from `docs/temporary/INBOX.md`.
- [x] 3.2 Run the full `kizoven-api` pytest suite (`.venv/bin/python -m pytest`) and confirm all tests pass.
- [x] 3.3 Restart `kizoven-api.service` and re-run live Block 3 (`curator`) on `job_20261207_053052_c64578`, verifying failover speed improvement and `03_clips_plan.json` output integrity.

## Workflow follow-up

- Archive the change via `openspec archive` and commit locally after user approval.
