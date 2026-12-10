---
date: 2026-12-10
expires: 2027-01-10
for: Research on multi-worker execution and GPU image upscaling
---

# Multi-worker leases and GPU image upscaling

## Question

How could several workers share the PostgreSQL queue safely, and where would a GPU image upscaler connect to the existing application?

## Findings

### Current job ownership

The queue claims the oldest available row with `FOR UPDATE SKIP LOCKED` and excludes jobs that already have a claimed item. The synchronous runner uses a process-local lock. Startup recovery can fail jobs another process is still running, and periodic recovery uses row age and a process-local set of active jobs. The queue's `heartbeat_at` is written at enqueue, claim, and completion. [Job repository](../../../kizoven-api/app/storage/db.py), [Job runner](../../../kizoven-api/app/orchestrator/runner.py), [API lifecycle](../../../kizoven-api/app/main.py)

### Proposed job lease

Give each execution attempt a fresh UUID and one renewable lease on its parent job. Queue state continues to describe the action, including rerenders and resumes. A queued job or a job awaiting review may have no lease. Roll out the schema and fenced writers together, after draining existing workers and reconciling legacy in-flight rows.

```sql
ALTER TABLE jobs
    ADD COLUMN lease_token uuid,
    ADD COLUMN lease_expires_at timestamptz,
    ADD CONSTRAINT jobs_lease_pair CHECK (
        (lease_token IS NULL) = (lease_expires_at IS NULL)
    );

CREATE INDEX jobs_lease_expiry_idx ON jobs (lease_expires_at)
    WHERE lease_token IS NOT NULL;
```

The examples use named bind parameters. `:ttl_seconds` is positive, `:timestamp_text` is the repository's UTC timestamp string for existing `TEXT` columns, and lease time comes from PostgreSQL. Use a short transaction for each acquisition, heartbeat, publication, or recovery batch. Take the parent job lock before changing child rows.

#### Queue claim

Select and lock one parent for the oldest eligible action. A job with an expired lease stays unavailable until recovery reconciles its previous attempt.

```sql
SELECT j.job_id, q.queue_id
FROM jobs AS j
JOIN job_queue AS q ON q.job_id = j.job_id
WHERE q.status = 'queued'
  AND j.status <> 'cancelled'
  AND j.lease_token IS NULL
  AND NOT EXISTS (
      SELECT 1 FROM job_queue AS held
      WHERE held.job_id = j.job_id AND held.status = 'claimed'
  )
ORDER BY q.created_at, q.queue_id
LIMIT 1 FOR UPDATE OF j SKIP LOCKED;
```

With that lock held, use the returned IDs in the same transaction. Both updates must return a row before committing and dispatching. Leave the job's business status to the action handler, since a rerender can preserve the parent status.

```sql
UPDATE job_queue AS q
SET status = 'claimed', worker_id = :worker_id,
    heartbeat_at = :timestamp_text, updated_at = :timestamp_text
WHERE q.queue_id = :queue_id AND q.job_id = :job_id AND q.status = 'queued'
  AND NOT EXISTS (
      SELECT 1 FROM job_queue AS held
      WHERE held.job_id = q.job_id AND held.status = 'claimed'
  )
RETURNING q.*;

UPDATE jobs
SET lease_token = :token,
    lease_expires_at = clock_timestamp() + make_interval(secs => :ttl_seconds)
WHERE job_id = :job_id AND lease_token IS NULL AND status <> 'cancelled'
RETURNING lease_token, lease_expires_at;
```

#### Synchronous acquire

Use the same lease for `run_block`, `run_all`, and `render_selected_clips`. Acquire it before changing business state or debiting credits. Validate user ownership and action-specific prerequisites under the job lock. Zero updated rows means the caller has no execution lease.

```sql
SELECT job_id, user_id, status FROM jobs WHERE job_id = :job_id FOR UPDATE;

UPDATE jobs AS j
SET lease_token = :token,
    lease_expires_at = clock_timestamp() + make_interval(secs => :ttl_seconds)
WHERE j.job_id = :job_id AND j.user_id = :user_id
  AND j.status <> 'cancelled' AND j.lease_token IS NULL
  AND NOT EXISTS (
      SELECT 1 FROM job_queue AS q
      WHERE q.job_id = j.job_id AND q.status IN ('queued', 'claimed')
  )
RETURNING j.lease_token, j.lease_expires_at;
```

#### Heartbeat, completion, and cancellation

Renew from a runner task during compute waits, with an interval shorter than the TTL and enough margin for transient DB delays. Use `jobs.lease_expires_at` as the authority. A queue heartbeat may also be updated for diagnostics in the same transaction. Zero rows means ownership is lost. An uncertain renewal permits no further publication until ownership is confirmed. Stop dispatching blocks and request compute cancellation when the lease is lost.

```sql
SELECT job_id FROM jobs WHERE job_id = :job_id FOR UPDATE;

UPDATE jobs
SET lease_expires_at = clock_timestamp() + make_interval(secs => :ttl_seconds)
WHERE job_id = :job_id AND lease_token = :token
  AND lease_expires_at > clock_timestamp() AND status <> 'cancelled'
RETURNING lease_expires_at;
```

For worker mutations, lock the job and recheck its token and expiry before applying changes in the same transaction. Fence block and clip state, queue completion, artifact publication, and billing settlement. On completion, make the final state changes and clear both lease fields atomically. In Review Mode, release the analysis lease at `awaiting_selection` and acquire a new one for rendering. User cancellation can revoke the lease under the parent lock, settle charges, and signal the active compute owner when reachable.

#### Startup and periodic recovery

Use the same bounded sweep at startup and periodically. In each transaction, lock expired jobs and reconcile only the returned attempts. The sample keeps the current fail-on-interruption policy. Retry policy is a separate question.

```sql
SELECT job_id, lease_token
FROM jobs
WHERE lease_token IS NOT NULL AND lease_expires_at <= clock_timestamp()
ORDER BY lease_expires_at, job_id
LIMIT :batch_size FOR UPDATE SKIP LOCKED;

-- For each returned pair, while holding its lock.
UPDATE jobs
SET lease_token = NULL, lease_expires_at = NULL,
    status = CASE WHEN status IN ('running', 'queued') THEN 'failed' ELSE status END,
    updated_at = :timestamp_text
WHERE job_id = :job_id AND lease_token = :expired_token
  AND lease_expires_at <= clock_timestamp()
RETURNING job_id;

-- Apply only if the lease-clearing update returned a row.
UPDATE job_queue
SET status = 'failed', error_message = :reason, updated_at = :timestamp_text
WHERE job_id = :job_id AND status = 'claimed';

UPDATE job_blocks
SET status = 'failed', error_message = :reason, updated_at = :timestamp_text
WHERE job_id = :job_id AND status = 'running';

UPDATE job_clips AS c
SET render_status = 'failed', render_error = :reason, updated_at = :timestamp_text
WHERE c.job_id = :job_id AND c.render_status = 'rendering'
  AND NOT EXISTS (
      SELECT 1 FROM job_queue AS q
      WHERE q.job_id = c.job_id AND q.status = 'queued'
        AND starts_with(q.action, 'rerender_clip:' || c.clip_id || ':')
  );
```

Settle pending charges against committed output references before committing recovery. Preserve ready clips, published outputs, and queued follow-up items. A later claim receives a fresh UUID. Queue polling or cross-process wakeups, SSE delivery, and any fleet-wide concurrency limits need separate coordination because the runner's dispatch and subscribers are process-local.

#### Attempt-scoped artifact publication

Give local workspaces and object keys an attempt namespace, such as `<job_id>/attempts/<lease_token>/`. Include the attempt in remote worker input and output paths. Stage every output there, including JSON manifests and clip assets. After all uploads finish, lock and validate the job lease and commit the manifest pointer or artifact references with the matching block or job state and any billing settlement. Resumed jobs read inputs through committed references. Downloads, prerequisite checks, and artifact caches should resolve the same references. A stale attempt can leave files in its own namespace. Garbage collection can reclaim unreferenced attempts after a grace period and must preserve anything still referenced by a committed manifest. Across hosts, workers need shared storage for committed inputs and outputs.

### GPU Image Upscaler integration points

The workbench currently calls `enhanceImageLocally` and saves image data URLs with the browser asset store. The following are candidate integration points for a server-backed workflow. [Canvas upscaler](../../../kizoven-app/src/lib/canvas-upscaler.ts), [Browser asset store](../../../kizoven-app/src/lib/upscaler-store.ts)

| Area | Integration point |
| --- | --- |
| `blocks/` | Use the `BlockAdapter` artifact contract for an image input and a typed result manifest with output key, dimensions, and format. The current `BlockRegistry` is built around the six clipper blocks. A tool-specific registry or an explicit registry extension could give upscaling its own pipeline. [Block contracts](../../../kizoven-api/app/blocks/base.py) |
| `compute/` | Add a GPU-capable adapter behind the compute boundary, with explicit dispatch, capacity, timeout, and cancellation behavior. The current factory selects local or E2B compute. Benchmark providers and model presets before selecting either. Track remote execution IDs by attempt for cancellation and recovery. [Compute adapters](../../../kizoven-api/app/compute/adapter.py) |
| `storage/` | Reuse upload, fetch, and download contracts. Validate uploaded image type and decoded dimensions, enforce byte and pixel limits, and authorize input and output access against job ownership. Stage GPU outputs by attempt and publish via the lease-protected reference. [Storage adapters](../../../kizoven-api/app/storage/adapter.py), [Job repository](../../../kizoven-api/app/storage/db.py) |
| `orchestrator/` | Dispatch an explicit upscaler action or tool type through the queue. Add tool-specific job options and state transitions for upload, GPU execution, and result readiness. Reuse lease, cancellation, and progress handling. Authenticate and authorize create, status, and download entry points. [Job runner](../../../kizoven-api/app/orchestrator/runner.py) |
| `billing/` | Define an integer credit quote separately from clipper rates. Use a stable idempotency key for the logical upscale request across attempts. Coordinate the debit and job state in one transaction, and use ledger settlement or an idempotent refund for a terminal failure or cancellation according to the eventual pricing rules. [Billing store](../../../kizoven-api/app/billing/store.py), [Active decisions](../../static/DECISIONS.md) |
| `kizoven-app/src/components/upscaler/` | Connect the workbench's run handler to authenticated upload and submission, show queued and processing states, and load the authorized output into the comparison and download UI. Keep scale, detail preset, and format in the request. Decide how remotely saved results appear alongside existing browser-local assets. [Image Upscaler Workbench](../../../kizoven-app/src/components/upscaler/ImageUpscalerWorkbench.tsx) |

## Conclusion

The job row can coordinate ownership across queued and synchronous execution, with attempt-scoped storage protecting published outputs from stale workers. The GPU path can reuse the adapter and ledger boundaries. Lease timing, GPU provider and model, pricing, and asset history behavior remain open.
