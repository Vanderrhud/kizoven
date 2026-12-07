# Design

## Context

See `proposal.md` for motivation and `specs/llm-resilience/spec.md` for behavioral requirements. Aligns with `D-007` (Provider-Agnostic Architecture) in `docs/static/DECISIONS.md` by isolating LLM provider clients and resilience logic in `kizoven-api/app/llm/` parallel to `app/compute/` and `app/storage/`.

## Goals / Non-Goals

**Goals:**
- Separate HTTP/SDK transport details (`GeminiLLMClient`, `OpenAICompatLLMClient`, extensible via `LLMProviderClient`) from `LiveCuratorAdapter` editorial logic.
- Cut worst-case primary-hang failover overhead by failing over immediately on timeout (`CURATOR_ATTEMPT_TIMEOUT_SEC=25.0` by default) and keeping healthy fallback targets sticky for repair/chunk follow-up calls in the same job.
- Preserve backwards compatibility when `CURATOR_LLM_CHAIN` is blank and keep `LLMConfigurationError` as a `RuntimeError` subclass with actionable env var names.

**Non-Goals:**
- Adding vendor SDK dependencies (`openai`, `anthropic`, `boto3` for Bedrock) — pure `httpx` keeps the app bundle injected into E2B sandboxes under 50 KB; additional SDK/HTTP clients can register via `LLMProviderClient` later.
- Cross-job global circuit-breaker state in PostgreSQL/Redis (per-job sticky preference solves intra-job latency without shared mutable state).

## Decisions

### 1. Explicit `provider:model` Chain + Backwards-Compatible Default Resolution
`parse_llm_chain(raw_chain, cfg)` splits comma-separated `provider:model` entries cleanly (lower-cased provider, trimmed non-empty model, order-preserving deduplication). When `CURATOR_LLM_CHAIN` is empty, configured providers are assembled deterministically (`openai_compat` if key + base URL + model are configured, then `gemini` primary + `gemini-flash-lite-latest` fallback when distinct).

### 2. HTTP & Error Matrix inside `ResilientLLMRouter`
- `httpx.TimeoutException`: **0 retries on same target** → immediate failover to next target if available (prevents stacking 25s + 25s on a hung endpoint).
- `httpx.HTTPStatusError`:
  - `429, 500, 502, 503, 504`: retry up to `CURATOR_RETRIES_PER_TARGET` (`1`) with short backoff (`1.5 * (retry_idx + 1)`), then failover to next target.
  - `404`: **0 retries** → immediate failover (model name missing/deprecated).
  - `401, 403`: failover only if a remaining target uses a **different** provider (avoids re-trying the same rejected key on the same provider).
  - `400` / other client errors: fail fast immediately.
- `httpx.TransportError`: retry up to `CURATOR_RETRIES_PER_TARGET`, then failover.
- `(ValueError, RuntimeError)` (malformed JSON, empty candidates/choices): **0 retries** → failover to next target if available.

### 3. Sticky `preferred_target` per `curate_transcript` Call
`LiveCuratorAdapter._curate_with_llm` tracks `sticky_target: LLMTarget | None = None`. Once any target succeeds, `sticky_target` is promoted to index 0 for any duration-repair retry or subsequent transcript chunk within that same job.

## Risks / Trade-offs

- [25s `CURATOR_ATTEMPT_TIMEOUT_SEC` too tight on massive >1h transcripts] → Clamped cleanly via `min(curator_timeout_sec, max(5.0, curator_attempt_timeout_sec))` and operator-tunable via `.env` without code changes, with full-transcript chunk fallback already capping prompt size.
- [E2B sandbox running stale defaults if new env vars are omitted] → `E2BSandboxComputeAdapter._build_sandbox_envs` explicitly forwards all `CURATOR_*` and `OPENAI_COMPAT_*` settings.
