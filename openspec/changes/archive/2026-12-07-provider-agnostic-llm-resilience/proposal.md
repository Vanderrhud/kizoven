# Proposal

## Why

Block 3 (`curator`) currently hardcodes Gemini REST HTTP calls, credentials checks, long `2 × 65s` primary retries, a single hardcoded fallback model, and `provider="gemini"` labels inside editorial curation logic, causing `83–125s` hangs during provider instability and violating Kizoven's provider-agnostic decision (`D-007`). Decoupling language model transport and resilience routing into a dedicated adapter layer keeps editorial curation vendor-neutral while cutting failover latency sharply.

## What Changes

- Introduce a dedicated provider-agnostic LLM adapter module (`kizoven-api/app/llm/`) defining a uniform JSON generation client interface (`gemini`, `openai_compat`, plus runtime provider registration) and a `ResilientLLMRouter`.
- Add configuration-driven fallback chains (`CURATOR_LLM_CHAIN`), fail-fast attempt timeouts (`CURATOR_ATTEMPT_TIMEOUT_SEC`, default `25.0`), and bounded per-target retries (`CURATOR_RETRIES_PER_TARGET`, default `1`), plus OpenAI-compatible endpoint settings (`OPENAI_COMPAT_*`).
- Implement fast failover: move immediately to the next target on timeout or `404` without retrying the hung target, retry fast transient HTTP errors (`429`/`5xx`) up to configured count, fail over across different providers on `401`/`403`, and reuse healthy targets sticky within the same job.
- Update `LiveCuratorAdapter` to delegate LLM calls to `ResilientLLMRouter` and record the actual winning `provider` and `model` in `03_clips_plan.json`, and forward the new curator/LLM env vars into E2B compute sandboxes.

## Capabilities

### New Capabilities

- `llm-resilience`: Provider-agnostic LLM JSON routing with ordered multi-provider fallback chains, fail-fast timeout failover, bounded transient retries, sticky per-job target reuse, and accurate provider/model telemetry.

### Modified Capabilities

## Impact

- `kizoven-api/app/llm/`: new `LLMProviderClient`, `GeminiLLMClient`, `OpenAICompatLLMClient`, and `ResilientLLMRouter`.
- `kizoven-api/app/config.py` & `kizoven-api/.env.example`: new `CURATOR_LLM_CHAIN`, `CURATOR_ATTEMPT_TIMEOUT_SEC`, `CURATOR_RETRIES_PER_TARGET`, and `OPENAI_COMPAT_*` settings.
- `kizoven-api/app/blocks/curator.py`: delegates LLM invocation to the router with sticky per-job target preference and accurate telemetry.
- `kizoven-api/app/compute/adapter.py`: forwards the new LLM resilience environment variables into E2B sandboxes.
- `docs/living/ARCHITECTURE.md` & `docs/temporary/INBOX.md`: register the new `app/llm/` component and clear the resolved Inbox item.
