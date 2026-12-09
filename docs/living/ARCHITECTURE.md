# Architecture

## System Overview

Kizoven is organized as a monorepo containing a public website, a creator workspace, and a backend API. The workspace communicates with the backend for video processing, while image enhancement currently runs in the browser. The video processing backend coordinates modular processing blocks through a job orchestrator, with separate compute and storage adapters.

## Components

| Component | Location | Responsibility |
| --- | --- | --- |
| Public Website | `kizoven-web/` | Product discovery, public pages, and workspace handoff. |
| Creator Workspace | `kizoven-app/` | User-facing content tools and asset management. |
| Backend API | `kizoven-api/app/api/` | Job creation, execution requests, artifact access, and progress events. |
| Auth Module | `kizoven-api/app/auth/` | First-party user accounts, `HttpOnly` session cookies, Google OAuth PKCE, and CSRF origin checks. |
| Job Orchestrator | `kizoven-api/app/orchestrator/` | Pipeline coordination, queue dispatch, recovery, and job lifecycle management. |
| Processing Blocks | `kizoven-api/app/blocks/` | Modular video processing. |
| LLM Adapter | `kizoven-api/app/llm/` | Provider-agnostic language model execution and fallback routing. |
| Data Contracts | `kizoven-api/app/contracts/` | Shared processing contracts and workspace validation. |
| Compute Adapter | `kizoven-api/app/compute/` | Abstract execution of processing workloads. |
| Storage Layer | `kizoven-api/app/storage/` | Database persistence and media artifact storage. |
| Image Processing | `kizoven-app/src/lib/canvas-upscaler.ts` | Browser-based image enhancement. |

`kizoven-api` enforces first-party session authentication and strict per-user job and clip ownership (`D-009`). Frontend workspace session integration (`kizoven-app` and `kizoven-web`) and credit balances are not yet wired.

## Primary Flows

### Video Clipper

1. The user submits a video URL or uploads a video through the workspace.
2. The backend creates a job and dispatches it through the processing queue.
3. The processing pipeline executes six modular blocks: Ingestor, Transcriber, Curator, Clip Fetcher, Reframer, and Renderer.
4. Auto Mode executes the complete pipeline. Review Mode pauses after curation for user selection before continuing.
5. The workspace receives job updates through Server-Sent Events and retrieves generated clips and artifacts through the API.

### Image Upscaler

1. The user selects an image.
2. Browser Canvas performs image resampling and sharpening.
3. The resulting image can be downloaded or saved to the local assets library.

### Assets Library

The workspace retrieves video job data from the backend and combines it with locally saved image assets.

## Data Storage

- PostgreSQL stores users, auth identities, sessions, OAuth PKCE states, video jobs, processing block states, queue entries, and clip metadata.
- Media files and processing artifacts are stored through the storage adapter, using either local filesystem storage or Cloudflare R2.
- Browser local storage holds saved image assets and local user preferences.

Database schemas and artifact contracts are defined in the code.

## External Integrations

- Deepgram: Speech-to-text processing.
- Gemini: Transcript analysis and clip curation.
- E2B: Remote compute execution.
- Cloudflare R2: Object storage.

## Technical Constraints and Rules

See D-002, D-006, and D-007 in [DECISIONS.md](../static/DECISIONS.md) for architectural requirements.

Current integrations do not necessarily fulfill all provider independence requirements.

The deployment topology and hosting providers remain undefined.
