# Credit Billing Spec Delta

## MODIFIED Requirements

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
