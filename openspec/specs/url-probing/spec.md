# url-probing Specification

## Purpose

Provide provider-agnostic external URL metadata probing so the API can fetch video title, duration, thumbnail, channel, and proportional clip range options through the configured compute backend without tying probe behavior to the host IP or a single vendor.

## Requirements

### Requirement: Host-side Anti-SSRF validation before compute dispatch

The system SHALL validate external URL schemes and resolve DNS targets on the host before dispatching any remote or local probe workload, rejecting unsafe private, loopback, link-local, or invalid targets immediately.

#### Scenario: Unsafe local or metadata URL rejected before sandbox creation

- **WHEN** a client requests `POST /api/probe` with a target URL resolving to a private, loopback, or link-local address
- **THEN** the API returns `HTTP 400` without spawning any compute sandbox or executing remote media probing

#### Scenario: Direct duration probe bypasses remote URL probing

- **WHEN** a client requests `POST /api/probe` with `duration_sec` provided directly
- **THEN** the API computes proportional `clip_range_options` locally and returns `HTTP 200` without invoking external URL probing

### Requirement: Provider-agnostic external URL probe routing

The API SHALL delegate external URL metadata probing to the active compute backend so probe requests use the active compute egress path in remote mode or local execution in local mode.

#### Scenario: Remote sandbox backend probes external URL and returns metadata

- **WHEN** `POST /api/probe` receives a valid public video URL while remote sandbox compute is active and mode is not `vps`
- **THEN** the backend probes the URL inside a remote compute sandbox and returns `HTTP 200` with `title`, `duration_sec`, `thumbnail_url`, `channel`, and `clip_range_options`

#### Scenario: URL passed without shell interpolation

- **WHEN** remote compute launches a probe worker command
- **THEN** the target URL is transmitted via environment variables rather than interpolated into a shell command string, and only compact metadata fields are returned

### Requirement: Execution mode and proxy configuration forwarding

External URL probing SHALL forward configured `YTDLP_PROXY` and cookies settings and respect `FETCHER_EXECUTION_MODE` (`auto`, `sandbox`, or `vps`) so operators can later switch to dedicated proxies without code changes.

#### Scenario: Host VPS execution mode bypasses sandbox creation

- **WHEN** `FETCHER_EXECUTION_MODE` is set to `vps`
- **THEN** external URL probing executes directly on the host without spawning a remote sandbox

#### Scenario: Auto mode falls back to host after sandbox bot-block without proxy

- **WHEN** `FETCHER_EXECUTION_MODE` is `auto`, no proxy is configured, and the remote sandbox probe fails with a platform bot-block error
- **THEN** the system terminates the remote sandbox first and retries probing once on the host

#### Scenario: Sandbox-only mode does not fall back on bot-block

- **WHEN** `FETCHER_EXECUTION_MODE` is `sandbox` and the remote sandbox probe fails with a platform bot-block error
- **THEN** the system terminates the remote sandbox and does not fall back to the host IP

### Requirement: Resource cleanup and sanitized error reporting

The compute backend SHALL release probe sandboxes after success or failure and normalize remote execution and timeout failures into structured `HTTP 422` errors without leaking internal infrastructure names.

#### Scenario: Remote timeout mapped to structured 422 error and sandbox cleaned up

- **WHEN** probing times out or exits non-zero inside the remote compute sandbox
- **THEN** the sandbox is terminated, active sandbox capacity is decremented back to zero leaked slots, and `POST /api/probe` returns `HTTP 422` with `error_code` and a `user_message` free of infrastructure terms
