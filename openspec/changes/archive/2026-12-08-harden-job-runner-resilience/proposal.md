# Proposal

## Why

`JobRunner` and `JobRepository` still contain five concurrency and failure-handling gaps:

1. Single-clip re-renders overwrite committed `job_clips.overrides` from stale pre-render reads, drop follow-up re-renders matched against `claimed` queue rows, and allow concurrent queue claims on the same job.
2. Synchronous `run_all` and `run_block` release `_lock` without waking the queue dispatcher, stranding queued work.
3. Queued `run_block` prerequisite errors bypass block failure handling and leave `jobs.status` stuck as `queued`.
4. `drain_queue_once` checks `active_sandboxes < max_sandboxes` before spawned tasks reserve capacity, over-claiming queued backlogs.
5. `_persist_job_clips_summary` silently exits on missing or invalid manifests, and crash/stale recovery ignores `rendering` clip rows.

## What Changes

- Harden `JobRepository` (`kizoven-api/app/storage/db.py`) so single-clip upserts can preserve committed `overrides` atomically, preserve `render_status = 'rendering'` when another `queued` re-render exists, narrow `rerender_clip` deduplication to unclaimed `queued` rows, serialize `claim_next_queue_item` per `job_id`, and recover orphaned/stale `rendering` clip rows.
- Harden `JobRunner` (`kizoven-api/app/orchestrator/runner.py`) to reserve concurrency slots synchronously in `drain_queue_once`, wake the dispatcher in a `finally` block after synchronous `run_all`/`run_block`, transition failed queued `run_block` jobs/blocks cleanly to `failed`, and raise explicit errors when a single-clip re-render finishes without a valid manifest entry.
- Defer full multi-worker distributed leases for `startup_recover` while deployment topology remains undefined (see [ARCHITECTURE.md](../../docs/living/ARCHITECTURE.md)); keep single-worker crash recovery immediate and extend it to orphaned `rendering` clip rows.
- Add PostgreSQL concurrency and async runner tests in `kizoven-api/tests/test_db_queue.py` and `kizoven-api/tests/test_api.py`.

## Capabilities

### New Capabilities

- `job-runner-resilience`: Orchestrator queue slot reservation, synchronous dispatcher wake-up, queued block failure handling, single-clip re-render override and queue serialization, and explicit manifest/orphan recovery guarantees.

### Modified Capabilities

<!-- None. Existing `api-db-atomicity` guarantees remain intact. Note: `rerender_clip` queue deduplication narrows from `('queued', 'claimed')` to `'queued'` so in-flight re-renders do not suppress newer follow-up re-render requests. -->

## Impact

- Affected code: `kizoven-api/app/orchestrator/runner.py`, `kizoven-api/app/storage/db.py`
- Affected tests: `kizoven-api/tests/test_db_queue.py`, `kizoven-api/tests/test_api.py`
- No breaking HTTP API changes and no PostgreSQL schema migrations required.
