# Proposal

## Why

External URL metadata probing (`POST /api/probe`) currently executes directly from the host VPS IP, which YouTube bot-blocks on the EC2 instance (`HTTP 422 source_blocked`), whereas remote sandbox egress succeeds cleanly on Block 1 and Block 4. Routing external URL probing through `ComputeAdapter` unblocks pre-production URL previewing on E2B without locking into a specific compute vendor (`D-007`), while keeping `YTDLP_PROXY` and `FETCHER_EXECUTION_MODE` intact for future live SaaS proxy use.

## What Changes

- Route external URL probing in `POST /api/probe` through `ComputeAdapter.probe_external_url(...)` after host-side Anti-SSRF validation passes.
- Add `--probe` execution support (`execute_sandbox_probe`) to `sandbox_worker.py` returning only compact probe metadata fields (`title`, `duration`, `thumbnail`, `channel`, `uploader`), receiving the URL via environment variables rather than shell interpolation.
- Implement `E2BSandboxComputeAdapter.probe_external_url(...)` to run probes inside an isolated E2B sandbox when `FETCHER_EXECUTION_MODE` is `auto` or `sandbox`, forward `YTDLP_PROXY` and cookies configuration, respect `FETCHER_EXECUTION_MODE=vps` or `auto` bot-block fallback, guarantee sandbox termination, and wrap sandbox SDK errors into standard `RuntimeError`/`TimeoutError` exceptions for clean `HTTP 422` classification.
- Out of scope: purchasing/configuring external proxy services, modifying Block 3 (`curator`) LLM resilience or duration adherence, and modifying frontend UI components.

## Capabilities

### New Capabilities

- `url-probing`: Provider-agnostic external URL metadata probing through `ComputeAdapter` with host-side Anti-SSRF validation, proxy/cookies forwarding, execution-mode fallback, and sanitized `HTTP 422` error reporting.

### Modified Capabilities

## Impact

- `kizoven-api/app/api/routes.py`: `POST /api/probe` becomes async and delegates external URL probing to `runner.compute.probe_external_url(...)`.
- `kizoven-api/app/compute/adapter.py`: adds `ComputeAdapter.probe_external_url(...)` default and `E2BSandboxComputeAdapter.probe_external_url(...)`.
- `kizoven-api/app/compute/sandbox_worker.py`: adds `execute_sandbox_probe(...)` and `--probe` CLI flag.
- `kizoven-api/tests/test_compute_adapter.py` and `kizoven-api/tests/test_api.py`: add unit and API route tests for compute-routed probing and error wrapping.
- `docs/temporary/INBOX.md`: update the probe finding note to reflect E2B routing for pre-production and deferred proxy evaluation for live SaaS launch.
