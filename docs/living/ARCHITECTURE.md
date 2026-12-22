# Architecture

## System Overview

Kizoven is organized as a monorepo containing a public website, a creator workspace, and a backend API. The workspace communicates with the backend for video processing and provides read-only access to previously saved browser-local images. The video processing backend coordinates modular processing blocks through a job orchestrator, with separate compute and storage adapters.

## Components

| Component | Location | Responsibility |
| --- | --- | --- |
| Public Website | `kizoven-web/` | Product discovery, public pages, and workspace handoff. |
| Creator Workspace | `kizoven-app/` | User-facing content tools and asset management. |
| API Entrypoint | `kizoven-api/app/main.py` | FastAPI assembly, tool registration, and embedded worker lifecycle. |
| Worker Entrypoint | `kizoven-api/app/worker.py` | Standalone CLI that delegates to the Clipper worker. |
| Platform Identity | `kizoven-api/app/platform/identity/` | First-party sign-in and sessions under `/api/auth/*`, plus profile preferences, password changes, session management, and account deletion under `/api/account/*`. |
| Platform Billing | `kizoven-api/app/platform/billing/` | Prepaid credit accounts and an append-only ledger (`D-010`), atomic debit, refund, and grant operations, and balance and ledger reads under `/api/billing/*`. |
| Platform Work | `kizoven-api/app/platform/work/` | PostgreSQL pooling, notifications, pagination cursors, and the tool registry. |
| Platform Storage | `kizoven-api/app/platform/storage/` | Media storage adapters, workspace validation, and signed media grants with range streaming. |
| LLM Adapter | `kizoven-api/app/platform/llm/` | Provider-agnostic language model execution and fallback routing. |
| Clipper Tool | `kizoven-api/app/tools/clipper/` | Clipper registration and pricing for analysis and render work. |
| Clipper API | `kizoven-api/app/tools/clipper/routes.py` | Job creation, execution requests, artifact access, and progress events. |
| Clipper Worker | `kizoven-api/app/tools/clipper/worker.py` | Runtime construction, standalone queue polling, lease reconciliation, and media cleanup. |
| Job Orchestrator | `kizoven-api/app/tools/clipper/runner.py` | Pipeline coordination, PostgreSQL-leased queue dispatch with heartbeats, expiry-only crash recovery, attempt-fenced artifact publication, and job lifecycle management. |
| Processing Blocks | `kizoven-api/app/tools/clipper/blocks/` | Ingestor locks the audio track, then Transcriber, Curator, Clip Fetcher, Reframer, and Renderer process it. Renderer verifies audio and publishes each clip independently. |
| Data Contracts | `kizoven-api/app/tools/clipper/contracts/` | Clipper processing contracts. |
| Compute Adapter | `kizoven-api/app/tools/clipper/compute/` | Local and E2B execution of Clipper workloads. |
| Clipper Job Repository | `kizoven-api/app/tools/clipper/db.py` | PostgreSQL persistence for jobs, clips, and the work queue. |

`kizoven-api`, `kizoven-app`, and `kizoven-web` implement end-to-end first-party session authentication and per-user job ownership (`D-009`). Operators fund credit accounts manually. Platform Billing enforces credit balances and the Clipper runner charges for analysis and renders and refunds failed or cancelled work.

The backend shares one settings class in `app/platform/config.py`. `app/main.py` registers Clipper with `ToolRegistry`, which supplies the tool's API routers, credit rates, and user-data erasure hook. Account deletion runs the hook inside the user deletion transaction and uses the identifiers it returns for media cleanup after commit.

The AST guard in `kizoven-api/tests/test_architecture_boundaries.py` limits platform application imports to `app/platform/` and limits each tool's application imports to the platform and its own package. It resolves relative imports and checks for legacy module paths in application code and tests.

## Primary Flows

### Authentication and Session Flow

1. Unauthenticated visitors to `kizoven-app` workspace routes are redirected to `/login?next=<encoded_path>` by `WorkspaceAuthGuard`.
2. Users sign up or sign in through `/api/auth/*` (Email + Password, plus env-configured Google OAuth PKCE), establishing an `HttpOnly` `kizoven_session` cookie and a companion non-sensitive `kizoven_auth_hint` cookie read by `kizoven-web`.
3. `AuthSessionProvider` hydrates user identity via `GET /api/auth/me` and wires `UserAvatarMenu` logout to `POST /api/auth/logout`.
4. `kizoven-app` sends browser credentials on `fetch` (`credentials: "include"`), SSE (`withCredentials: true`), and `kizoven-api` media artifact elements (`crossOrigin="use-credentials"`), while omitting credentials on direct external presigned object-storage uploads.
5. The account API uses the same session cookie and CSRF origin checks. Password rotation preserves the requesting session and revokes other active sessions. Confirmed account deletion rejects active owned work and erases the account, all sessions and identities, owned jobs, and the user’s credit history in one transaction. On success, the workspace clears the requesting user’s saved browser images and returns to sign-in, with a separate message if server media cleanup is pending.

### Video Clipper

1. The user submits a video URL or uploads a video through the workspace. Distinct local uploads are isolated per job without filename-only deduplication, and enqueueing performs full-duration credit preflight whenever source duration is known before analysis.
2. Engine 1 ingests the source, locks its audio track, transcribes it, and curates clips. It records source analysis separately and saves each curated clip as a draft.
3. Auto Mode confirms planned clips when the owner can fund all of them. Review Mode pauses for clip selection and draft edits. An underfunded Auto Mode job also pauses at selection with its drafts intact.
4. Engine 2 runs Clip Fetcher, Reframer, and Renderer for each confirmed clip. Each export binds a frozen revision and writes a receipt with its outcome. Parallel sibling clips hold separate queue leases and merge shared manifests under a per-job lock. Edits advance the draft head while an export runs, and a failed or expired export is refunded and can be retried independently.
5. The API streams authorized job snapshots from PostgreSQL `job_events`. SSE clients resume with `Last-Event-ID` or `after_event_id` and retrieve generated clips and artifacts through the API.

Span mapping and trim validation use a 90,000 ticks/s integer timebase and expose seconds in JSON. Renderer derives ASS centiseconds from the same ticks and aligns crop dimensions and offsets to even pixels. FFmpeg loads the pinned SIL OFL fonts through `fontsdir`. Local workers (`app/assets/fonts`), the E2B template image (`/opt/autoclipper/fonts`), and browser public assets (`public/fonts`) share byte-identical binaries verified against the same SHA-256 manifest.

For landscape smart framing, Reframer decodes the clip window in one sequential FFmpeg pass at up to 360p. It detects scene cuts from half-second anchors and keeps JPEG pairs at each anchor and 100 ms later for focal tracking. OpenCV handles decoding if the proxy fails. Subtitle-only rerenders with compatible media and framing reuse `clips_raw` and `04_crop_plan.json` and run only Renderer.

Owners of new uploaded-media jobs can initialize a resumable session and inspect which parts still need uploading. The API stages local parts on disk or issues R2 multipart URLs and records part ETags in PostgreSQL. Staging under `uploads/.staging/` stays private. Completion verifies the byte count and any supplied SHA-256 before promoting the file to `uploads/<filename>` and sealing the job's source reference. Engine 1 waits while a session is active. Aborting releases staged data and lets the owner start a fresh session or use the single-shot upload.

Job owners can request short-lived playback grants for rendered clips, clean subtitle-free clips, and posters. Playback URLs work without cookies and support HTTP `206` byte ranges. The grants tell clients when to renew, and editor reads indicate whether the clean clip is available. Separate download grants serve clip media as attachments with header-safe filenames. R2 grants point directly to object storage. Local grants use signed URLs and check that the job still exists on each request. Set the same `MEDIA_GRANT_SECRET` on all API instances that share local storage. An instance with no configured secret generates its own signing key at startup.

With `EMBEDDED_WORKER=false`, the API enqueues background work and the standalone worker claims it, reconciles stale leases, and sweeps durable media cleanup. PostgreSQL `LISTEN/NOTIFY` wakes the worker and SSE readers through one shared listener per process, with polling during listener outages. [Split deployment commands](../../README.md#4-run)

### Assets Library

The workspace retrieves video job data from the backend and reads saved browser-local images for owner-scoped preview, download, and deletion. The local image section appears only when the current user has saved items.

`GET /api/jobs` and `GET /api/clips` return owner-scoped pages in the `jobs` and `clips` arrays. Both accept a `limit` from 1 to 100 (default 50) and return `limit`, `has_more`, and `next_cursor`. Omit `cursor` for the first page. When `has_more` is true, pass the opaque `next_cursor` as `cursor` with the same endpoint and `job_id` filter, if present. The final page returns `next_cursor: null`. Jobs and user-wide clips are ordered newest first with ID tie-breakers. Clips filtered by `job_id` are ordered by ascending clip ID.

## Data Storage

- PostgreSQL stores users and their account preferences, auth identities, sessions, OAuth PKCE states, credit accounts and ledger entries, video jobs, processing block states, leased queue entries (`lease_token`, `lease_expires_at`), and draft clip heads in `job_clips`, frozen `clip_revisions`, and `clip_exports` receipts. The account API reads and writes preferences directly in PostgreSQL.
- Media files and processing artifacts are stored through the storage adapter on the local filesystem or in Cloudflare R2. Worker runs stage artifacts under attempt-scoped staging paths and fence publication against the active lease before updating canonical manifests. PostgreSQL tracks outstanding writers and commits job-scoped media cleanup records with job and account erasure. A background worker retries and verifies local and configured object storage cleanup after commit. Pending cleanup is tied to its original storage location. Outstanding R2 upload grants keep cleanup pending until write quiescence can be verified.
- Browser local storage holds previously saved images under a user-scoped key. These images remain available for preview, download, and deletion only in the original browser and origin; new image creation is not available.

E2B validates each block's typed output manifest and publishes only its declared media, scoped to the target clip for single-clip work. Media uploads precede the manifest. The sandbox can write to `attempts/<token>/` and read staged prerequisites before falling back to canonical storage. Staged receipts stay out of the parent job's R2 artifact cache. After successful publication, Renderer removes the rendered raw slices from sandbox disk and retains the R2 copies for clean playback.

Database schemas and artifact contracts are defined in the code.

## External Integrations

- Deepgram: Speech-to-text processing.
- Gemini: Transcript analysis and clip curation.
- E2B: Remote compute execution.
- Cloudflare R2: Object storage.

## Technical Constraints and Rules

See D-002, D-006, D-007, D-013, and D-014 for architectural requirements. [DECISIONS.md](../static/DECISIONS.md)

Current integrations do not necessarily fulfill all provider independence requirements.

The deployment topology and hosting providers remain undefined.
