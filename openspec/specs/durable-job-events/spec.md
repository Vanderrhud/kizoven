# durable-job-events Specification

## Purpose

Persists job progress snapshots in an append-only PostgreSQL event log and streams cross-process, session-authorized Server-Sent Events (SSE) with cursor resumption via `Last-Event-ID` or `after_event_id`.

## Requirements

### Requirement: Append-Only PostgreSQL Job Event Log and Cross-Process Notification

Whenever job or clip progress changes are broadcast, the system MUST append an ordered event row to PostgreSQL `job_events` with a monotonically increasing `event_id` and emit a PostgreSQL `NOTIFY` signal on `kizoven_job_events` so separate HTTP API processes observe updates produced by standalone workers without shared in-memory state.

#### Scenario: Worker broadcast persists a durable event visible to another process

- **WHEN** a worker process records a job progress update in PostgreSQL while an HTTP API process serves `GET /api/jobs/{job_id}/events`
- **THEN** PostgreSQL stores the event in `job_events` with a strictly increasing `event_id`, emits a notification on `kizoven_job_events`, and the separate HTTP API process streams the update to the connected SSE client

#### Scenario: Deleting a job cascades its durable event history

- **WHEN** a job is deleted from PostgreSQL
- **THEN** all `job_events` rows belonging to that `job_id` are removed via foreign-key cascade without affecting other jobs' events

### Requirement: Resumable Authorized SSE Streaming with Event Cursors

`GET /api/jobs/{job_id}/events` MUST include the SSE `id:` field when emitting durable events, support resuming missed events via the `Last-Event-ID` header or `after_event_id` query parameter, fall back to polling if a `LISTEN` connection drops, and enforce active session and job ownership authorization before streaming each event.

#### Scenario: Client resumes missed progress events after temporary disconnect

- **WHEN** a client disconnects after receiving `event_id = N`, additional events `N + 1` and `N + 2` are appended for the same job, and the client reconnects with `Last-Event-ID: N` (or `?after_event_id=N`)
- **THEN** the SSE endpoint replays events `N + 1` and `N + 2` in ascending `event_id` order with matching `id:` lines and continues streaming subsequent updates until a terminal state or disconnect

#### Scenario: Fresh SSE connection emits current state and avoids replaying older history

- **WHEN** an authorized client connects to `GET /api/jobs/{job_id}/events` without `Last-Event-ID` or `after_event_id`
- **THEN** the endpoint emits the current job snapshot (tagged with the latest `event_id` when available) and subsequently streams only events with `event_id` greater than that cursor

#### Scenario: Session revocation terminates an active durable SSE stream

- **WHEN** an SSE client is connected to `GET /api/jobs/{job_id}/events` and its session is revoked or the job is deleted before the next event or heartbeat
- **THEN** the endpoint stops streaming without emitting unauthorized events
