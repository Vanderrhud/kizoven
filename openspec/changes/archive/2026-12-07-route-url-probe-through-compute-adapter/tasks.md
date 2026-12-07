# Tasks

## 1. Sandbox Probe Worker

- [x] 1.1 Add `execute_sandbox_probe` and `--probe` CLI support in `kizoven-api/app/compute/sandbox_worker.py` returning compact metadata fields via `RESULT_MARKER` and verify with a dedicated unit test in `kizoven-api/tests/test_compute_adapter.py`.

## 2. Compute Adapter Probe Routing

- [x] 2.1 Add `ComputeAdapter.probe_external_url` default method and `E2BSandboxComputeAdapter.probe_external_url` (env-var URL passing without shell interpolation, `YTDLP_PROXY` and cookies forwarding, `FETCHER_EXECUTION_MODE` handling, guaranteed sandbox cleanup, and SDK exception wrapping) in `kizoven-api/app/compute/adapter.py`, and verify with unit tests in `kizoven-api/tests/test_compute_adapter.py`.

## 3. API Route Integration & Tracking

- [x] 3.1 Update `POST /api/probe` in `kizoven-api/app/api/routes.py` to await `runner.compute.probe_external_url(...)` after host-side Anti-SSRF validation, and add route delegation + error classification tests in `kizoven-api/tests/test_api.py`.
- [x] 3.2 Update the YouTube bot-block note in `docs/temporary/INBOX.md` to reflect E2B sandbox routing for pre-production and deferred proxy evaluation for live SaaS launch.

## 4. Integration Verification

- [x] 4.1 Run the full `kizoven-api` pytest suite (`.venv/bin/python -m pytest`) and confirm all tests pass.
- [x] 4.2 Restart `kizoven-api.service` and verify live `/api/health`, Anti-SSRF rejection (`HTTP 400`), live YouTube `/api/probe` (`HTTP 200`), and zero leaked sandboxes (`active_sandboxes == 0`).

## Workflow follow-up

- Archive the change via `openspec archive` and commit locally after user approval before moving to Inbox Items #2 and #3.
