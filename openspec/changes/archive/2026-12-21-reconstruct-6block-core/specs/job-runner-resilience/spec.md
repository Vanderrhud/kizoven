# Spec Delta

## ADDED Requirements

### Requirement: PostgreSQL Job Leases and Heartbeat Renewal

Active queue executions MUST acquire a PostgreSQL-backed execution lease (`lease_token` and `lease_expires_at`) when claimed, periodically renew `lease_expires_at` via heartbeat while executing, and require matching `lease_token` ownership on terminal status updates.

#### Scenario: Claimed execution receives a unique lease token and expiration

- **WHEN** a queued job or re-render item is claimed from `job_queue`
- **THEN** PostgreSQL records a non-empty `lease_token` and a future `lease_expires_at` timestamp on the claimed execution record

#### Scenario: Active execution renews its lease heartbeat while running

- **WHEN** a claimed execution runs longer than the heartbeat renewal interval
- **THEN** the orchestrator extends `lease_expires_at` in PostgreSQL only while `lease_token` still matches the active lease

#### Scenario: Stale lease token cannot overwrite terminal job or queue state

- **WHEN** an older worker attempts to mark a queue item, block, or job completed or failed after its `lease_token` has been invalidated or replaced
- **THEN** PostgreSQL rejects the fenced write and leaves the newer execution state intact

### Requirement: Expiry-Only Crash Recovery

Startup recovery and periodic stale reconciliation MUST fail and settle refunds only for claimed or running executions whose PostgreSQL `lease_expires_at` has elapsed, rather than unconditionally failing all active jobs whenever an API instance starts.

#### Scenario: Freshly leased active job survives another process startup check

- **WHEN** `startup_recover` runs while another healthy execution holds a non-expired `lease_expires_at`
- **THEN** recovery leaves the healthy active job, its blocks, and its billing charges untouched

#### Scenario: Expired lease transitions to failed and triggers idempotent refund

- **WHEN** `startup_recover` or stale reconciliation inspects a claimed or running execution whose `lease_expires_at` is in the past
- **THEN** recovery marks the expired execution failed, transitions orphaned rendering clip rows without pending queued re-renders to failed, and settles unfinished credit refunds once

### Requirement: Attempt-Scoped Artifact Staging and Fenced Publication

Execution attempts MUST stage generated workspace artifacts under attempt-scoped staging paths and verify active lease ownership before promoting or publishing canonical manifests and outputs to storage, preventing an expired or superseded worker from overwriting newer artifacts.

#### Scenario: Superseded attempt is blocked from publishing canonical artifacts

- **WHEN** an execution attempt loses its PostgreSQL lease before publication completes
- **THEN** the attempt aborts manifest promotion and storage upload so previously committed or newer attempt outputs remain unmodified

#### Scenario: Active leased attempt publishes canonical artifacts cleanly

- **WHEN** an execution attempt still holds its valid `lease_token` at publication time
- **THEN** staged outputs are promoted and synced to canonical storage paths with media written before JSON manifests
