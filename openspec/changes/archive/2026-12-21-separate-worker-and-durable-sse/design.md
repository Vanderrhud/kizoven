# Design

## Context

See `proposal.md` for motivation and scope. On the `feat/reconstruct-6block-core` baseline (`D-013`), `kizoven-api` already persists execution leases (`jobs.lease_token`, `jobs.lease_expires_at`), renews heartbeats, performs expiry-only recovery, and fences artifact publication per attempt. However, queue draining and periodic stale reconciliation still run inside the FastAPI process (`app/main.py`), and `GET /api/jobs/{job_id}/events` listens only to process-local `JobRunner._subscribers`.

This design covers **Wave A1** only: separating the worker process from the HTTP API and making SSE progress delivery durable across processes using PostgreSQL (`D-005`, `D-007`). Two-engine per-clip export fan-out and frozen revision receipts are deferred to **Wave A2**.

## Goals / Non-Goals

**Goals:**
- Allow `kizoven-api` to run purely as an HTTP control plane (`EMBEDDED_WORKER=false`) while keeping `EMBEDDED_WORKER=true` as the default so all existing local dev workflows and tests remain backward-compatible.
- Provide a first-class standalone worker entrypoint (`python -m app.worker`, plus `--once` for deterministic verification) sharing the existing `JobRepository`, `BillingStore`, `StorageAdapter`, `ComputeAdapter`, and `JobRunner`.
- Persist job progress snapshots in PostgreSQL `job_events` and use PostgreSQL `LISTEN/NOTIFY` (with automatic polling fallback) to deliver cross-process SSE updates with `Last-Event-ID` / `after_event_id` resumption.
- Keep session revocation and job ownership checks enforced before emitting every SSE event or heartbeat.

**Non-Goals:**
- Introducing Redis, RabbitMQ, or any new broker service (`D-005`, `D-007`).
- Refactoring into `platform/*` vs `tools/clipper` folders (explicitly deferred by the founder until a second tool is added).
- Splitting Blocks 4–6 into per-clip export queue items, frozen `clip_revisions`, or `clip_exports` receipts (Wave A2).
- Modifying frontend (`kizoven-app` / `kizoven-web`) UI or systemd unit files on the host (systemd deployment remains an explicit operator/owner step).

## Decisions

### 1. PostgreSQL `job_events` Table + `LISTEN/NOTIFY` Instead of Redis Pub/Sub
- **Decision:** Add an append-only `job_events` table (`event_id BIGSERIAL PRIMARY KEY`, `job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE`, `event_type TEXT NOT NULL DEFAULT 'job_update'`, `payload JSONB NOT NULL`, `created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()`, indexed on `(job_id, event_id)`). Call `pg_notify('kizoven_job_events', job_id || ':' || event_id)` inside the same transaction when inserting an event, and `pg_notify('kizoven_job_queue', job_id)` inside `enqueue_job` when inserting a new `job_queue` row.
- **Rationale:** Zero new infrastructure (`D-005`, `D-007`), atomic visibility with committed database state, and full replayability on transient mobile/browser disconnects via `Last-Event-ID` / `after_event_id`.
- **Alternatives Considered:** Redis Pub/Sub (adds a new dependency and loses missed messages on disconnect unless paired with Redis Streams); pure DB polling without `NOTIFY` (adds latency or unnecessary DB load).

### 2. Dedicated Autocommit Listener Connection with Polling Fallback
- **Decision:** Implement a lightweight async/thread-safe `LISTEN` helper (using a dedicated `psycopg` autocommit connection, outside the query connection pool) for both the standalone worker (`kizoven_job_queue`) and an SSE event hub/waiter (`kizoven_job_events`). If the `LISTEN` connection fails or drops, readers fall back cleanly to short-interval PostgreSQL polling (`worker_poll_interval_sec`, `sse_poll_interval_sec`) and reconnect automatically.
- **Rationale:** Using a single shared listener hub per process (fanning out wake-up signals per `job_id` to local SSE waiters) avoids opening one dedicated PostgreSQL connection per connected browser tab, protecting `db_pool_max` and PostgreSQL `max_connections`.
- **Alternatives Considered:** One `LISTEN` connection per SSE HTTP request (exhausts PostgreSQL connections under concurrent browser tabs).

### 3. `EMBEDDED_WORKER` Gate Defaults to `True`
- **Decision:** Add `embedded_worker: bool = True`, `worker_poll_interval_sec: float = 1.0`, and `sse_poll_interval_sec: float = 0.5` to `Settings`. Pass `embedded_worker=cfg.embedded_worker` to `JobRunner`.
  - When `embedded_worker=False`, `create_app()` and `lifespan()` skip `runner.startup_recover()`, `runner.drain_queue_once()`, and `_reconcile_loop()`, and `runner.drain_queue_once()` / `_ensure_dispatcher_awake()` called from HTTP routes become no-ops.
  - Synchronous routes (`/run-all`, `/run/{block_name}` with `async_mode=false`) remain untouched for existing tests/dev calls, while background queue execution is owned by `app/worker.py`.
  - `runner.worker_drain_once()` (or `drain_queue_once(force=True)`) is used by `app/worker.py` so the standalone worker always claims and executes queue items regardless of `EMBEDDED_WORKER`.
- **Rationale:** Preserves 100% compatibility with the existing 401-test suite and single-command local dev while cleanly isolating the HTTP API when `EMBEDDED_WORKER=false`.

### 4. Durable SSE Cursor Semantics
- **Decision:**
  - `GET /api/jobs/{job_id}/events` parses `after_event_id` query param (if provided) or `Last-Event-ID` header (ignoring non-positive/malformed values gracefully).
  - When a positive cursor is provided, the endpoint replays all `job_events` for `job_id` with `event_id > cursor` in order (emitting `id: <event_id>\nevent: job_update\ndata: <json>\n\n`), updating `cursor` after each frame. If no newer events exist yet and `once=true`, emit the current snapshot once so `once=true` callers always receive a frame.
  - When no cursor is provided, read `cursor = repo.get_latest_job_event_id(job_id)` before/alongside reading the current enriched snapshot, emit the initial snapshot (including `id: <cursor>` when `cursor > 0`), and then tail all `job_events` with `event_id > cursor`.
  - To prevent missing an event committed between reading the initial snapshot and subscribing to wake-up notifications, register the wake-up waiter *before* querying the initial cursor/snapshot.
  - On each event and heartbeat, verify `authorized()` (session valid + job still owned) before yielding.

### 5. Standalone Worker Lifecycle (`app/worker.py`)
- **Decision:** `app/worker.py` builds the shared backend runtime (`Settings`, `JobRepository`, `BillingStore`, `BlockRegistry`, `StorageAdapter`, `ComputeAdapter`, `JobRunner`), calls `runner.startup_recover()`, starts periodic stale reconciliation and `_sweep_media_cleanup` background loops, and drains `job_queue` immediately on startup, on every `kizoven_job_queue` notification, and every `worker_poll_interval_sec`. Supports `--once` (runs startup recovery + one drain pass + awaits active dispatched tasks + exits cleanly) and graceful `SIGTERM`/`SIGINT` handling (stops claiming new items, awaits in-flight tasks up to a bounded grace window, cancels background loops, closes DB pool).

## Risks / Trade-offs

- **Row growth in `job_events`:** Each broadcast inserts a JSONB snapshot row. → *Mitigation:* `ON DELETE CASCADE` cleans up events when jobs are deleted, and `job_events` volume per job is small (tens of rows per job lifecycle). Optional retention pruning can be added later if needed without changing the contract.
- **`LISTEN` connection drop on DB restart or idle timeout:** A dropped listener connection could delay SSE or worker wake-ups. → *Mitigation:* Both worker and SSE event hub automatically reconnect on error and fall back to bounded polling (`worker_poll_interval_sec` / `sse_poll_interval_sec`), guaranteeing eventual delivery even if `NOTIFY` is missed.
- **Duplicate initial event when connecting without cursor:** An event appended concurrently with initial snapshot load could arrive right after the initial frame. → *Mitigation:* Registering the wake-up listener before reading `cursor` ensures no missed events; emitting an already-reflected snapshot once is harmless because SSE payloads are full idempotent job snapshots.
