# credit-billing Specification

## Purpose

Provide an exact, auditable prepaid credit system for Kizoven, including credit accounts, an append-only ledger, Video Clipper component charging with automatic refunds, and an authenticated billing read API, consistent with `D-010`.

## Requirements

### Requirement: Integer Credit Accounts

The system SHALL keep one credit account per user in PostgreSQL whose balance is a non-negative integer number of credits, created lazily with a zero balance on first access.

#### Scenario: First access creates a zero-balance account
- **WHEN** an authenticated user without a credit account calls `GET /api/billing/balance`
- **THEN** the system creates the account with a balance of `0` and returns `200 OK` with `balance: 0`

#### Scenario: Balance can never go negative
- **WHEN** a debit larger than the current balance is attempted, including under concurrent requests
- **THEN** the system rejects the debit and leaves the balance unchanged

### Requirement: Append-Only Credit Ledger

The system SHALL record every balance change as an immutable ledger entry containing the signed integer `amount`, resulting `balance_after`, `entry_type` (`grant`, `charge`, or `refund`), machine-readable `reason`, optional `job_id` and `clip_id`, and unique `idempotency_key`, in the same transaction as the balance change. Application code SHALL NOT update or directly delete entries. Permanent account erasure SHALL remove entries only through the credit account's database cascade.

#### Scenario: Balance equals the ledger sum
- **WHEN** any sequence of grants, charges, and refunds has completed for a user
- **THEN** the account balance equals the sum of that user's ledger `amount` values

#### Scenario: Repeated operation with the same idempotency key
- **WHEN** a debit, refund, or grant is submitted again with an `idempotency_key` that already exists
- **THEN** the system applies no second balance change and returns the original ledger entry

#### Scenario: Permanent account erasure cascades the ledger
- **WHEN** permanent account erasure commits
- **THEN** the credit account and all its entries are gone in that transaction, other users' balances and entries remain intact, and no final debit or refund entry is created for erasure

#### Scenario: Ordinary project deletion preserves billing history
- **WHEN** an individual job is deleted outside permanent account erasure
- **THEN** the ledger retains existing entries, including those referencing the deleted job, and any outstanding charge settlement uses append-only entries

### Requirement: Credit Rates From Configuration

The system SHALL read the Video Clipper credit rates (analysis credits per started minute, render credits per clip for `720p`, and render credits per clip for `1080p`) from server configuration validated as positive integers, and SHALL expose the active rates through the billing API.

#### Scenario: Reading active rates
- **WHEN** an authenticated user calls `GET /api/billing/balance`
- **THEN** the response includes the integer `rates` for analysis per minute and for render per clip at each supported resolution

#### Scenario: Invalid rate configuration
- **WHEN** the server starts with a missing, non-integer, zero, or negative credit rate override
- **THEN** startup fails with a clear configuration error instead of charging an unintended amount

### Requirement: Analysis Charge Based on Measured Duration

The system SHALL charge the analysis fee once per job, after Block 1 has produced a valid server-measured source duration and before Block 2 starts, as `ceil(duration_sec / 60)` multiplied by the analysis rate, using the duration recorded in `01_meta.json` and never a client-supplied value.

#### Scenario: Charging analysis after ingest
- **WHEN** Block 1 completes for a job whose measured duration is 125 seconds, the analysis rate is `r`, and the owner has at least `3 * r` credits
- **THEN** the system debits exactly `3 * r` credits with a `charge` ledger entry linked to the job and then starts Block 2

#### Scenario: Insufficient credits after ingest
- **WHEN** Block 1 completes and the owner's balance is lower than the analysis fee
- **THEN** the system does not debit any credits, does not start Block 2, and fails the job with the stable error code `insufficient_credits`

#### Scenario: Missing or invalid measured duration
- **WHEN** Block 1 finishes without a valid positive duration in its metadata
- **THEN** the system fails the job without any charge

#### Scenario: Analysis charged only once
- **WHEN** Blocks 1-3 are re-run or a crashed job is recovered after the analysis charge was already recorded
- **THEN** the system does not charge the analysis fee a second time

### Requirement: Render Charge Per Selected Clip

The system SHALL charge the render fee per clip by `output_resolution` when clip rendering starts: when the owner confirms clip selection in Review Mode, or when analysis finishes in Auto Mode. The charge for a set of clips SHALL be a single atomic operation that either debits all clips or none.

#### Scenario: Review Mode selection is charged before rendering
- **WHEN** the owner selects `n` clips via `POST /api/jobs/{job_id}/select-clips` and holds at least `n` times the resolution's render rate
- **THEN** the system debits `n` times that rate with one `charge` entry per clip and then dispatches per-clip exports for Blocks 4-6

#### Scenario: Insufficient credits at clip selection
- **WHEN** the owner submits a selection whose total render fee exceeds the balance
- **THEN** the system responds `402 Payment Required` with error code `insufficient_credits`, leaves the selection and the balance unchanged, and keeps the job awaiting selection

#### Scenario: Insufficient credits in Auto Mode after analysis
- **WHEN** an Auto Mode job finishes analysis and the owner cannot afford rendering all planned clips
- **THEN** the system renders nothing, issues no render charge, keeps the analysis charge, preserves all curated draft clips, and transitions the job to `awaiting_selection` with `auto_export_paused_reason` / `error_code` set to `insufficient_credits`

#### Scenario: Re-render uses the normal render rate
- **WHEN** the owner requests a clip re-render or retries a previously failed (and refunded) clip via `POST /api/jobs/{job_id}/clips/{clip_id}/rerender` with sufficient credits
- **THEN** the system debits that clip's render rate once with a `charge` entry linked to the job and clip before enqueueing the per-clip export

#### Scenario: Insufficient credits for re-render
- **WHEN** the owner requests a re-render without enough credits
- **THEN** the system responds `402 Payment Required` with error code `insufficient_credits` and changes neither the clip state nor the balance

### Requirement: Automatic Refunds

The system SHALL refund a charge with a `refund` ledger entry for the same amount, linked to the same job and clip, when the charged work fails or is cancelled before producing its output. A single charge SHALL never be refunded more than once.

#### Scenario: Analysis fails after charge
- **WHEN** Block 2 or Block 3 fails, or the job is cancelled, before analysis output exists
- **THEN** the system refunds the full analysis charge once

#### Scenario: Clip render fails
- **WHEN** rendering of a charged clip fails or is cancelled before that clip's output is available
- **THEN** the system refunds that clip's render charge and does not refund clips that rendered successfully

#### Scenario: Refund after crash recovery
- **WHEN** startup recovery resets an orphaned running job whose charged work did not finish
- **THEN** the system refunds the unfinished charges exactly once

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

### Requirement: Billing Read API

The system SHALL expose authenticated, owner-scoped endpoints `GET /api/billing/balance` and `GET /api/billing/ledger`, where the ledger is ordered newest-first and cursor-paginated with a bounded page size. Billing endpoints SHALL require a valid session and SHALL never reveal another user's data.

#### Scenario: Reading ledger history
- **WHEN** an authenticated user calls `GET /api/billing/ledger?limit=20`
- **THEN** the system returns at most 20 of that user's entries newest-first with `entry_type`, `amount`, `balance_after`, `reason`, `job_id`, `clip_id`, `created_at`, and a cursor for the next page when more exist

#### Scenario: Unauthenticated access
- **WHEN** a request without a valid session calls any billing endpoint
- **THEN** the system responds `401 Unauthorized`

### Requirement: Operator Credit Grant

The system SHALL provide an operator-only command-line tool that grants a positive integer number of credits to a user identified by email with a mandatory reason, recorded as a `grant` ledger entry. No public HTTP endpoint SHALL allow a user to grant credits to any account.

#### Scenario: Operator funds a user
- **WHEN** an operator runs the grant tool with an existing user's email, a positive amount, and a reason
- **THEN** the balance increases by that amount and a `grant` ledger entry records the reason

#### Scenario: Invalid grant is rejected
- **WHEN** the tool is run with an unknown email or a non-positive amount
- **THEN** it exits with an error and changes no balance

### Requirement: Live Credit Display in the App

The `kizoven-app` workspace SHALL show the live credit balance in the sidebar, the account menu, and `/billing`, SHALL list the ledger history on `/billing`, and SHALL show the total credit cost before the user confirms clip rendering. Mocked credit numbers and monthly-limit presentation SHALL be removed.

#### Scenario: Billing page shows live data
- **WHEN** a signed-in user opens `/billing`
- **THEN** the page shows the balance and ledger entries returned by the billing API, with an empty state when there are no entries

#### Scenario: Cost shown before rendering
- **WHEN** a user in Review Mode has selected clips
- **THEN** the confirm action shows the total credit cost, and if the balance is lower the app shows an insufficient-credits state linking to `/billing` instead of failing silently

#### Scenario: Top-up not yet available
- **WHEN** a user looks for a way to buy credits
- **THEN** the app states that purchasing is not yet available and does not present an unsupported payment action
