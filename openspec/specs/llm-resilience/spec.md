# llm-resilience Specification

## Purpose

Provide vendor-neutral language model routing and fault tolerance for Block 3 curation so Kizoven can swap or chain multiple LLM providers via configuration, fail over rapidly when a model hangs or errors, and report exact provider and model telemetry.

## Requirements

### Requirement: Provider-agnostic LLM chain configuration and pluggable clients

The backend SHALL support an ordered fallback chain of `provider:model` targets and a pluggable provider client interface so multiple vendors can execute curation prompts without changing editorial curation logic.

#### Scenario: Explicit multi-provider chain parsed in priority order

- **WHEN** `CURATOR_LLM_CHAIN` specifies ordered `provider:model` targets across distinct providers
- **THEN** the router resolves and invokes configured targets in that exact order using the matching provider client

#### Scenario: Malformed chain entry rejected immediately

- **WHEN** `CURATOR_LLM_CHAIN` contains an entry without `provider:model` syntax or references an unregistered provider
- **THEN** configuration resolution fails fast with an actionable configuration error before issuing network calls

#### Scenario: Custom provider registered at runtime

- **WHEN** an additional provider client is registered into the router and named in `CURATOR_LLM_CHAIN`
- **THEN** curation invokes that client seamlessly without modifying curator business logic

### Requirement: Fail-fast timeout failover vs bounded transient retry

The LLM router SHALL enforce bounded per-attempt timeouts, move immediately to the next target when a request times out or returns 404, and perform bounded retries only on fast transient server or rate-limit errors.

#### Scenario: Hung target times out and fails over immediately

- **WHEN** the primary target exceeds the configured per-attempt timeout
- **THEN** the router skips retrying that hung target and immediately fails over to the next configured target

#### Scenario: Transient server error retries within limit then fails over

- **WHEN** a target returns a fast retryable error (`429`, `500`, `502`, `503`, or `504`)
- **THEN** the router retries that target up to `CURATOR_RETRIES_PER_TARGET` times before failing over to the next target

#### Scenario: Client bad-request error fails fast

- **WHEN** a target returns `HTTP 400`
- **THEN** the router raises the error without burning retries or failing over across targets

### Requirement: Sticky healthy target reuse within a curation job

When an earlier call inside a curation job fails over to a healthy secondary target, subsequent calls within that same job SHALL prioritize the healthy target first rather than re-attempting the failing primary target.

#### Scenario: Repair call reuses healthy fallback target first

- **WHEN** an initial curation call times out on target one and succeeds on target two, and a follow-up duration repair call runs in the same job
- **THEN** the repair call invokes target two directly first without wasting latency retrying target one

### Requirement: Backwards-compatible defaults, credential checks, and telemetry

When `CURATOR_LLM_CHAIN` is unset, the backend SHALL construct an ordered default chain from configured credentials, raise an actionable configuration error if no provider has valid credentials, and persist the actual winning provider and model.

#### Scenario: Missing credentials raise actionable configuration error

- **WHEN** neither Gemini nor OpenAI-compatible credentials are configured
- **THEN** curation fails immediately with an actionable configuration error before sending any request

#### Scenario: OpenAI-compatible target records accurate output telemetry

- **WHEN** curation succeeds via an OpenAI-compatible provider and model
- **THEN** the persisted clips plan records that exact provider and model rather than hardcoding another vendor

### Requirement: Remote compute environment parity

Remote compute sandbox dispatchers SHALL forward all LLM chain, timeout, retry, and provider endpoint settings so sandbox execution matches host behavior.

#### Scenario: E2B sandbox receives resilience and provider settings

- **WHEN** a block runs inside a remote E2B compute sandbox
- **THEN** the sandbox environment includes `CURATOR_LLM_CHAIN`, `CURATOR_ATTEMPT_TIMEOUT_SEC`, `CURATOR_RETRIES_PER_TARGET`, `CURATOR_TIMEOUT_SEC`, and configured OpenAI-compatible endpoint variables
