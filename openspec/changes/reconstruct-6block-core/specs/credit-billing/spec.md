# Spec Delta

## MODIFIED Requirements

### Requirement: Insufficient Credit Preflight

The system SHALL reject starting a job from `POST /api/jobs/{job_id}/enqueue` and the run endpoints with `402 Payment Required` and error code `insufficient_credits` before any download starts whenever the owner's balance cannot cover the required analysis fee: using full-duration `ceil(duration_sec / 60)` multiplied by the analysis rate when source duration is already known before analysis, and falling back to one analysis minute when duration is not yet known.

#### Scenario: Empty balance cannot start a job

- **WHEN** a user with fewer credits than the analysis rate enqueues a job whose duration is not yet known
- **THEN** the system responds `402 Payment Required` with `insufficient_credits` and starts no processing

#### Scenario: Full-duration preflight rejects underfunded job when source duration is known

- **WHEN** a job already has a known positive source duration (such as from pre-enqueue metadata or existing `01_meta.json`) requiring `N` billable minutes and the owner's balance covers one minute but is lower than `N` multiplied by the analysis rate
- **THEN** `POST /api/jobs/{job_id}/enqueue` and run endpoints respond `402 Payment Required` with `insufficient_credits` before starting ingestion or analysis

#### Scenario: Full-duration preflight permits enqueue when balance covers known duration

- **WHEN** a job has a known positive source duration requiring `N` billable minutes and the owner's balance is at least `N` multiplied by the analysis rate
- **THEN** preflight succeeds and the job proceeds to execution while still billing against server-measured `01_meta.json` duration before Block 2
