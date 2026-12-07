# Design

## Context

See `proposal.md` for motivation and `specs/url-probing/spec.md` for behavioral requirements. Currently, `POST /api/probe` in `kizoven-api/app/api/routes.py` executes `LiveIngestorAdapter.probe_external_url(...)` synchronously in the host process, while pipeline blocks run through `ComputeAdapter` (`LocalComputeAdapter` or `E2BSandboxComputeAdapter`). On the EC2 host (`54.169.166.219`), YouTube rejects unproxied `yt-dlp` probes, whereas E2B sandboxes succeed cleanly. Meanwhile, existing `tests/test_api.py` monkeypatches `fake_ingestor.probe_external_url` with a single-argument function `(raw_url: str)`.

## Goals / Non-Goals

**Goals:**
- Route external URL probing in `POST /api/probe` through `ComputeAdapter.probe_external_url(...)` cleanly while staying compatible with `LocalComputeAdapter` and test stubs.
- Support `YTDLP_PROXY`, `YTDLP_COOKIES_PATH`, and `FETCHER_EXECUTION_MODE` (`auto` | `sandbox` | `vps`) consistently with Blocks 1 and 4.
- Return compact probe metadata from `sandbox_worker.py --probe` without leaking E2B SDK exceptions (`CommandExitException`, `TimeoutException`) as `HTTP 500`.

**Non-Goals:**
- Persistent warm probe sandbox pooling (may be reconsidered if latency or launch cost requires optimization later).
- Configuring paid proxy providers or modifying Block 3 (`curator`) logic.

## Decisions

### 1. Delegate `/api/probe` via `ComputeAdapter.probe_external_url(...)`
Add a concrete async `probe_external_url(self, raw_url, *, ingestor, timeout_sec=None)` method on `ComputeAdapter` whose default implementation runs `await asyncio.to_thread(ingestor.probe_external_url, raw_url)` (single positional argument to preserve monkeypatched test compatibility). `E2BSandboxComputeAdapter` overrides this method to execute `python3 -m app.compute.sandbox_worker --probe` inside an ephemeral E2B sandbox unless `FETCHER_EXECUTION_MODE=vps`.
- *Alternative considered*: Buying/configuring `YTDLP_PROXY` immediately. Rejected for pre-production per owner guidance; proxy support stays wired in env forwarding and `.env.example` for live SaaS launch.

### 2. Dedicated `--probe` mode in `sandbox_worker.py` with env-var URL input
Pass `AUTOCLIPPER_PROBE_URL`, `YTDLP_PROXY`, `PROBE_TIMEOUT_SEC`, duration bounds, and optional `YTDLP_COOKIES_PATH` in `envs`, and invoke the fixed command `python3 -m app.compute.sandbox_worker --probe`. Make `--job-id` and `--block` optional unless `--probe` is omitted. `execute_sandbox_probe` calls `LiveIngestorAdapter.probe_external_url` and emits a compact JSON dict (`title`, `duration`, `thumbnail`, `channel`, `uploader`) via `RESULT_MARKER` stdout framing, avoiding megabyte-scale raw format dumps over stdout.

### 3. Explicit E2B SDK exception wrapping before `HTTP 422` classification
`e2b`'s `CommandExitException` and `TimeoutException` inherit from `SandboxException -> Exception`, not Python's built-in `RuntimeError` or `TimeoutError`. Inside `E2BSandboxComputeAdapter._run_probe_inside_sandbox` and `probe_external_url`, catch sandbox command/timeout exceptions, extract `stderr`/`stdout`, raise `TimeoutError` for timeouts (checked via `isinstance(..., TimeoutError)`, `"timeout"` in exception type name, or `"timed out"` in detail) and `RuntimeError` for other command failures, after releasing the sandbox and semaphore slot in `finally:`.

## Risks / Trade-offs

- [Cold-start sandbox latency on `/api/probe`] → Keep sandbox payload minimal (`build_app_code_bundle` < 50 KB), extend/cap sandbox timeout closely to `probe_timeout_sec`, and rely on `E2BSandboxComputeAdapter._sem` to bound concurrent sandboxes.
- [E2B egress IPs eventually flagged by YouTube at higher volume] → Preserve `YTDLP_PROXY` env forwarding and `FETCHER_EXECUTION_MODE` switching so live SaaS can enable a proxy without architectural rework.
