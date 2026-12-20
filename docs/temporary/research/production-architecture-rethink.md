---
date: 2026-12-15
expires: 2027-01-15
for: Consolidated single-source tracker of approved reconstruction decisions, open founder items, retained technical contracts from Codex Runs #1-#5, and the phased execution roadmap
---

# Kizoven Master Reconstruction & Decision Tracker

> Use [Project HQ](https://app.notion.com/p/43a77ea3e81a819c949cd95440696a4f) for current milestones, work items, and pending management decisions. **Active baseline (`2026-12-20`)**: `D-013` in [DECISIONS.md](../../static/DECISIONS.md) supersedes `D-012` and removes unapproved product caps from active scope. Sections 3–4 retain the historical technical audit and guardrails. Check current code, active decisions, and OpenSpec for implementation and approved behavior.

## Question

How should Kizoven resolve its competing plans, track what is already locked versus what still awaits founder approval, retain essential technical contracts from the Codex architecture/product/player audits, and execute a sane, runnable reconstruction without stalling?

## Findings

### 1. Approved Decisions, Rejected Assumptions & Parked Items (Audited `2026-12-20`)

The founder audited the `2026-12-15` assumptions on `2026-12-20`, moved `D-012` to Inactive, and established `D-013` in [DECISIONS.md](../../static/DECISIONS.md) alongside `D-011` as the clean active baseline:

| # | Area | Status (`2026-12-20`) | Ruling / Active Commitment |
| --- | --- | --- | --- |
| **1** | **Architecture & core stabilization (`D-013`)** | **Approved** | Keep the three apps (`kizoven-web`, `kizoven-app`, `kizoven-api`), PostgreSQL, six modular blocks (`D-002`, `D-005`, `D-006`), provider independence (`D-007`), and default `process_mode = "auto"` with existing presets (`angle_preset`, `framing_mode`, `subtitle_preset`, `720p`/`1080p`). Stabilize sequentially with PostgreSQL job leases (`lease_token`, `lease_expires_at`), heartbeat, expiry-only recovery, and attempt-scoped artifact staging/fenced publication. |
| **2** | **Launch content scope (`D-011`)** | **Approved** | Launch for **speech-led highlights** plus **narrated hybrid tutorials/demos** that stand on speech. Remove temporary Canvas Upscaler creation while keeping owner-scoped read/download access for prior local images. *(Note: `no_matches` 0-clip free outcome is **Parked** — see row 5.)* |
| **3** | **Intake bounds (`1A`)** | **Rejected by founder (2026-12-20)** | Pre-launch strict intake caps (`10s–60m`, `1 GiB`, `1 active discovery`, `3 discoveries/day`) are **Rejected by founder (2026-12-20)**. Keep existing codebase duration bounds (`10s–10800s`) without daily discovery caps. Keep audio track locking (`selected_audio_format`/`selected_audio_language`) from Ingestor through Clip Fetcher and local upload anti-collision. |
| **4** | **Output quality & Auto-Export (`2C`)** | **Partially Rejected (`2026-12-20`)** | **Auto-Export cap (`up to 3 clips from up to 5 drafts`) is Rejected by founder (2026-12-20)**. Keep default `process_mode = "auto"` alongside Review Mode. **Approved**: honest `1080p` export guard (never upscale `720p` intermediate or `<1080p` source), inward-trim raw clip reuse within buffer bounds, Renderer audio verification (no silent mute export), and independent per-clip publication to `06_render_manifest.json`. |
| **5** | **Credit settlement & preflight (`D-010`, `D-013`)** | **Approved (Preflight) / Parked (`no_matches`, rates)** | **Approved**: Keep immediate integer credit debit + idempotent refunds, and perform full-duration credit preflight when source duration is known before analysis. **Parked**: `no_matches` 0-clip free outcome, commercial credit rates (`7/3/4` remain dev env settings), and auto-retry vs fail-on-expiry policy (keep current fail+refund on expired lease). |
| **6** | **Quick-Fix Editor & Curator clip count** | **Partially Rejected (`2026-12-20`)** | **Quick-Fix trim nudge cap (`±3s per edge`) is Rejected by founder (2026-12-20)** (no ±3s trim cap). **Hard `max_clips = 5` default forcing is Rejected/Parked by founder (2026-12-20)** as a hard cap (fix `JobConfig.model_dump()` bug via `explicit_clip_range` so proportional clip scaling works when not explicitly overridden). **Approved**: persistent draft Quick-Fix `PATCH` overrides in `job_clips`, `expected_head_revision_id` (`409` conflict guard), and unified editor/renderer word boundary intersection. |
| **7** | **72-hour automatic deletion scheduler** | **Parked** | **Parked** (not an active locked requirement). Do not treat a 72-hour automatic deletion scheduler as a mandatory commitment in `reconstruct-6block-core`. |
| **8** | **Validation & commercialization path** | **Approved** | Founder self-tests end-to-end on own staging/EC2 infrastructure (using operator credits) before wiring commercial checkout, production hosting, and public launch. |
| **9** | **Account deletion policy** | **Approved** | Real permanent account & workspace data hard delete in `kizoven-api` so the Privacy Policy promise stays truthful. |
| **10** | **Target languages (Mixed ID + EN)** | **Approved** | Support and evaluate mixed Indonesian and English content across UI copy, speech-to-text accuracy, highlight curation, and subtitle rendering. |
| **11** | **Full UI overhaul before launch** | **Approved** | Rebuild and polish UI on top of the stabilized Auto Clipper & Quick-Fix flow instead of patching legacy UI twice. |

### 2. Decisions Still Pending Founder Approval or Discussion

#### 2A. Needs Founder Confirmation Before Baseline Cleanup / Coding

- [x] **Cleanup of legacy design docs & Git branches (Done 2026-12-15)**: Deleted `frontend/redesign` and `brainstorming/frontend`; preserved `DESIGN-PROGRESS.md`, `DESIGN-SPECIFICATION.md`, and `MASTER-UI-UX-DESIGN-PARAMETERS.md` outside `docs/living/` at `/root/kizoven-archive/design-docs/` as UI/UX reference material for the Phase 4 redesign.
- [x] **Clean baseline health verification (Done 2026-12-15)**: Verified `kizoven-api` pytest against disposable `autoclipper_test`, `kizoven-app` and `kizoven-web` quality checks, unit tests, and production builds, plus strict OpenSpec validation on `main@cafe65b`.

#### 2B. Parked / Explicitly Deferred Items (Not Active Locked Requirements)

- [ ] **Parked**: 72-hour automatic deletion scheduler and paid retention tiers.
- [ ] **Parked**: `no_matches` 0-clip free outcome.
- [ ] **Parked**: V1 feature exclusion list removals (do not treat historical Codex V1 exclusion proposals as mandatory deletions).
- [ ] **Parked**: Commercial credit rates (`7/3/4` remain development environment settings), credit pack sizes, payment gateway provider (e.g., QRIS/Stripe), currencies, discounts, and any promotional free re-export allowance (`D-010` open boundary).
- [ ] **Parked**: Auto-retry vs fail-on-expiry policy on expired leases (retain current fail + idempotent refund on expired lease).
- [ ] **Deferred**: Final commercial hosting vendor, cloud region, multi-worker fleet scaling, dedicated `YTDLP_PROXY` budget, and provider swaps.
- [ ] **Deferred**: Pure visual-only/silent AI discovery, subtitle translation/dubbing, Brand Kit, and GPU Image/Video Upscaling (Milestone 3).

### 3. Consolidated Verified Code & Copy Defects (`main@cafe65b`)

| Area | Verified Mechanism & Location | Impact |
| --- | --- | --- |
| **Execution ownership & recovery** | `create_app()` and `lifespan` run `startup_recover()`, failing all `running`/`claimed` jobs globally and settling billing; completion updates by `queue_id` without lease fencing; SSE subscribers are process-local ([main.py](../../../kizoven-api/app/main.py#L58), [db.py](../../../kizoven-api/app/storage/db.py#L1184), [db.py](../../../kizoven-api/app/storage/db.py#L1498), [runner.py](../../../kizoven-api/app/orchestrator/runner.py#L199)). | Rolling restarts or >1 process can kill and refund healthy active jobs while stale workers still write outputs. |
| **Review flow & Quick Edit persistence** | Review pauses before media fetch with no playable preview; `PATCH /jobs/{job_id}/clips/{clip_id}` returns 200 without saving plan-only clips; Quick Edit drawer directly triggers paid `/rerender` without a video viewport ([runner.py](../../../kizoven-api/app/orchestrator/runner.py#L760), [ProjectProcessingStage.tsx](../../../kizoven-app/src/components/clipper/ProjectProcessingStage.tsx#L243), [routes.py](../../../kizoven-api/app/api/routes.py#L882), [ClipQuickEditDrawer.tsx](../../../kizoven-app/src/components/clipper/ClipQuickEditDrawer.tsx#L123)). | Creators cannot inspect drafts before paying, pre-export edits can vanish, and every save charges a rerender. |
| **Track identity drift** | Ingestor selects original-language audio ([ingestor.py](../../../kizoven-api/app/blocks/ingestor.py#L363)), while Clip Fetcher independently re-resolves external streams with generic `bestaudio` ([clip_fetcher.py](../../../kizoven-api/app/blocks/clip_fetcher.py#L893)). | Multi-dub URLs can export dubbed audio mismatched with original-language subtitles. |
| **Silent mute export bug** | `_has_audio_stream()` returns `False` on `ffprobe` error/bad JSON ([renderer.py](../../../kizoven-api/app/blocks/renderer.py#L478)); Renderer exports video-only and marks success ([renderer.py](../../../kizoven-api/app/blocks/renderer.py#L642)). | Speaking clips can silently publish as muted MP4s on transient `ffprobe` failures. |
| **Dynamic clip count bypassed** | Job creation stores full `JobConfig.model_dump()` ([db.py](../../../kizoven-api/app/storage/db.py#L538)), so Curator sees `min_clips`/`max_clips` in `model_fields_set` ([curator.py](../../../kizoven-api/app/blocks/curator.py#L932)) and skips proportional scaling; schema also forbids empty clip arrays ([schemas.py](../../../kizoven-api/app/contracts/schemas.py#L422)). | Proportional clip counts are bypassed and valid zero-match outcomes raise errors instead of clean free recovery. |
| **Resolution upgrade & inward-trim refetch** | `buffer_start == trim_start` forces refetch on inward trims ([clip_fetcher.py](../../../kizoven-api/app/blocks/clip_fetcher.py#L349)), while resolution overrides can route to `["renderer"]` only on 720p intermediates ([runner.py](../../../kizoven-api/app/orchestrator/runner.py#L472), [clip_fetcher.py](../../../kizoven-api/app/blocks/clip_fetcher.py#L120)). | Creators can pay `1080p` rates for upscaled `720p` clips, while small trims re-fetch unnecessarily. |
| **Batch-end publication loss** | Renderer stages all clips in one loop and publishes outputs + manifest only after the loop completes ([renderer.py](../../../kizoven-api/app/blocks/renderer.py#L515)). | Late clip failure discards earlier valid renders in the same batch. |
| **Preflight, upload & URI collision** | Enqueue checks only 1 analysis minute upfront before charging full duration ([runner.py](../../../kizoven-api/app/orchestrator/runner.py#L231), [runner.py](../../../kizoven-api/app/orchestrator/runner.py#L279)); uploads lack chunked/resumable sessions and active deduplication keys on raw URI/filename ([routes.py](../../../kizoven-api/app/api/routes.py#L295), [routes.py](../../../kizoven-api/app/api/routes.py#L465), [adapter.py](../../../kizoven-api/app/storage/adapter.py#L432)). | Long jobs fail post-ingest for credits, and distinct local files sharing a name can collide with existing jobs. |
| **Media delivery, parity & worker I/O** | `307` redirects to expiring R2 URLs paired with `crossOrigin="use-credentials"` ([routes.py](../../../kizoven-api/app/api/routes.py#L602), [ProjectWorkspace.tsx](../../../kizoven-app/src/components/clipper/ProjectWorkspace.tsx#L545)); editor omits boundary-crossing words that renderer intersects ([routes.py](../../../kizoven-api/app/api/routes.py#L724), [renderer.py](../../../kizoven-api/app/blocks/renderer.py#L169)); multiple `<video>` elements stay mounted ([ProjectWorkspace.tsx](../../../kizoven-app/src/components/clipper/ProjectWorkspace.tsx#L571)); Assets loads full `listJobs` ([AssetsLibraryWorkspace.tsx](../../../kizoven-app/src/components/assets/AssetsLibraryWorkspace.tsx#L171)); worker sync relies on mtime/size ([sandbox_worker.py](../../../kizoven-api/app/compute/sandbox_worker.py#L123)). | Risk of broken R2 playback/seeking, word mismatch between editor & burned ASS, multi-decoder exhaustion, and slow library/worker scaling. |
| **Public copy, deletion & cleanup gaps** | Pricing/privacy copy mentions subscription tiers (violating `D-010`) and permanent account erasure while `DELETE /account` only deactivates ([kizoven-web/messages/en.json](../../../kizoven-web/messages/en.json#L156), [kizoven-web/messages/en.json](../../../kizoven-web/messages/en.json#L223), [account_routes.py](../../../kizoven-api/app/auth/account_routes.py#L124)); 72-hour cleanup methods have no wired scheduler. | Public legal/pricing promises conflict with actual system behavior; backend needs hard-delete implementation + wired cleanup. |

### 4. Retained Technical Contracts & Guardrails (Consolidated from Codex Audits)

- **Parameter Progressive Disclosure & Historical V1 Exclusions *(Parked — do not treat exclusions as active removals; `D-013` governs active scope)***: Historical audit guidance favored progressive disclosure alongside existing presets (`angle_preset`, `framing_mode`, `subtitle_preset`, `720p`/`1080p`), verified `audio_track`, honest `quality` `720p`/`1080p`, and Quick-Fix durable revisions. Note: bounded Auto-Export (`3 of 5`), Quick-Fix `±3s` per-edge trim cap, strict `60m / 1 GiB / 3 per day` intake caps, and hard `max_clips = 5` forcing were **Rejected by founder (2026-12-20)**; the V1 feature exclusion list removals are **Parked**.
- **Media Player & Clean Preview Delivery**: Use one thin headless controller over native HTML5 `<video>` (no third-party playback framework in V1), enforce a single active decoder across draft review, gallery, and Assets, support `playsInline` and mobile `375px` layouts, issue separate playback grants (`crossOrigin="anonymous"` to R2 with verified HTTP `206 Range` and auto-renewal) vs attachment downloads, and stream lightweight clean short candidate slices for Quick-Fix previews.
- **WYSIWYG Parity & Data Safety**: Standardize on an integer `90,000 ticks/s` source timeline, unify word-span boundary inclusion between editor and renderer, use deterministic even-aligned integer crop math, pin identical font binaries across browser and worker images, use a deterministic light blur recipe for `fit_full_frame`, enforce `expected_head_revision_id` (`409` multi-tab conflict protection), publish worker manifests directly, protect active artifacts via tombstones/pinning during deletion, paginate Assets Library summaries, and keep internal frontend media boundaries clean (`src/lib/media/`, `src/components/media/`, `src/features/clipper/editor/`) for future tool reuse.

### 5. Milestones, Execution Order & Anti-Chaos Operating Rules

1. **Milestones**:
   - *Milestone 1 — Clean Baseline & Shippable Auto Clipper Core* (Upscaler creation removed while preserving prior local downloads, real account hard delete + aligned pricing/privacy copy, core 6-block backend stabilization under `D-013` / `reconstruct-6block-core`, reliable upload & audio track locking, persistent Quick-Fix revisions, verified `720p` & honest `1080p` export, and rebuilt workspace/landing UI).
   - *Milestone 2 — Founder Self-Testing Validation, Commerce & Public Launch* (rigorous founder self-testing across Indonesian & English videos, reliability/unit-cost verification, final UI visual QA + 1 prepaid credit pack + Google OAuth/abuse controls + production hosting/domain).
   - *Milestone 3 — Multi-Tool Expansion* (starts only after Milestone 2 passes: server-backed Image Upscaling → Video Upscaling + parked visual-only discovery).
2. **Sequential Implementation Phases** (each phase runs through one active OpenSpec change and leaves the system buildable and verified; aligned with `D-013`):
   - *Phase 1 (Completed)*: Remove Image Upscaler creation/marketing surfaces (preserve user-scoped local download access), implement real account hard delete (`DELETE /account` + cascading/object cleanup), and fix `subscription` copy in public pricing pages.
   - *Core 6-Block Stabilization (`reconstruct-6block-core`, active per `D-013`)*: PostgreSQL job leases (`lease_token`, `lease_expires_at`) with heartbeat and expiry-only recovery, attempt-scoped artifact staging and fenced publication, full-duration credit preflight when source duration is known, audio track locking from Ingestor through Clip Fetcher, upload anti-collision, Renderer audio verification and per-clip manifest publication, honest `1080p` guard and inward-trim raw clip reuse, Curator `explicit_clip_range` proportional scaling fix, and persistent draft Quick-Fix `PATCH` overrides in `job_clips` with `expected_head_revision_id` (`409`) and unified editor/renderer word boundary intersection.
   - *Follow-on UI & Media Delivery*: Playable candidate previews, playback grant + Range delivery, and full UI overhaul on the stabilized Auto Clipper + Quick-Fix experience (desktop & `375px` mobile verified).
   - *Parked / Future Evaluation*: `no_matches` 0-clip free outcome, 72-hour automatic deletion scheduler, commercial credit rates, auto-retry vs fail-on-expiry policy, and V1 feature exclusion list removals (revisit only if explicitly approved by the founder).
   - *Pre-Launch & Commerce*: Founder self-testing end-to-end cost & reliability instrumentation, 1 prepaid credit pack + payment gateway + OAuth/production hosting + multi-worker dispatch only when measured bottlenecks require it.
3. **Anti-Chaos Operating Rules**:
   - Founder owns product promises and approved baseline decisions (`D-011`, `D-013`); reopen only on real test or cost evidence.
   - Follow the [Operating Protocol](https://app.notion.com/p/43a77ea3e81a8131b57fe8bbab4f9715) for OpenSpec sequencing and backlog intake.
   - Codex provides implementation + verification evidence across builds, happy paths, and failure recovery.
   - Measure usable drafts, exports completed, failures, and API/compute cost at every test batch.

### 6. Backend Architecture Reconstruction Map (Implemented vs. Partial vs. Remaining)

This map tracks architectural items from the Codex blueprints (excluding UI redesign and items rejected or parked by the founder) against the codebase on branch `feat/reconstruct-6block-core`:

| Status | Architecture Item | Current State / Remaining Gap |
| --- | --- | --- |
| **Implemented** | PostgreSQL job leases, heartbeats, expiry-only recovery, and attempt-scoped staging/fenced publication | `jobs.lease_token`, `jobs.lease_expires_at`, `attempts/<lease_token>/`, and lease-checked completion/recovery live in `db.py`, `runner.py`, `workspace.py`, and `adapter.py`. |
| **Implemented** | Full-duration credit preflight when source duration is known | Enforced before analysis in `runner.py` and `POST /api/jobs` + `/enqueue`. |
| **Implemented** | Local upload anti-collision | `uploaded_media` jobs no longer deduplicate solely by raw filename; explicit `upload_fingerprint` supported. |
| **Implemented** | Original audio track locking (`Ingestor` -> `Clip Fetcher`) | `selected_audio_format` and `selected_audio_language` persisted in `01_meta.json` and honored during fetch. |
| **Implemented** | Renderer audio verification & independent per-clip manifest publication | `ffprobe` errors fail loudly; rendered MP4 audio verified; each clip publishes independently to `06_render_manifest.json`. |
| **Implemented** | Honest `1080p` guard, inward-trim raw clip reuse, and Curator proportional scaling fix | Rejects `<1080p` upscale, reuses buffered raw clips on inward trims, and preserves `explicit_clip_range` across DB round-trips. |
| **Implemented** | Persistent draft Quick-Fix overrides, `expected_head_revision_id` (`409`), and editor/renderer word parity | Plan-only draft edits persist in `job_clips` with `revision_id`; editor uses the same word-span intersection helper as Renderer. |
| **Implemented** | Permanent account hard delete & durable media cleanup | Landed in Phase 1b on `main`. |
| **Implemented** | Two-engine / two-workflow split (Source Analysis vs. independent Per-Clip Export) *(Wave A2, archived `2026-12-21-two-engine-clip-exports`)* | Engine 1 (Blocks 1–3) tracks `analysis_status` and seeds draft rows; Auto Mode & Review Mode fan out into independent per-clip export queue items with per-queue-item leases, parallel sibling execution, locked shared manifest merges, partial-failure isolation, independent retry, and graceful Auto Mode low-balance pause at `awaiting_selection`. |
| **Implemented** | Separate entity state machines (`Source` / `Discovery` / `Clip Revision` / `Export`) *(Wave A2, archived `2026-12-21-two-engine-clip-exports`)* | `jobs.analysis_status` / `source_version`, immutable frozen `clip_revisions`, per-clip `clip_exports` receipts, `head_revision_id` / `exported_revision_id` / `has_unrendered_edits`, and lightweight `subtitle_style` overrides live in `db.py`, `runner.py`, `routes.py`, `schemas.py`, and `renderer.py`. |
| **Partial** | Staging-to-immutable upload pipeline | Filename collision is fixed and uploads lock once processing starts, but chunked/resumable uploads and separate staging-to-immutable verification are not built. |
| **Implemented** | Separate worker process from HTTP API & cross-process durable SSE events *(Wave A1, archived `2026-12-21-separate-worker-and-durable-sse`)* | Standalone `python -m app.worker` (`--once` + graceful shutdown), `EMBEDDED_WORKER=false` control-plane isolation, PostgreSQL `job_events`, shared `LISTEN/NOTIFY` hub with polling fallback, and `Last-Event-ID`/`after_event_id` resumable SSE live in `worker.py`, `db.py`, `runner.py`, `main.py`, and `routes.py`. |
| **Remaining** | Multi-tool modular boundary (`platform/{identity,billing,assets,work}` vs. `tools/clipper`) | Modules remain unified under `app/` with `BlockRegistry` tied to the six Video Clipper blocks. |
| **Parked** | Playable draft preview pipeline *(Parked 2026-12-21)* | Deferred by founder until after founder self-testing to keep V1 lean (`Auto` result-first; Quick-Fix on rendered clips streams clean `clips_raw` via `#7`). |
| **Implemented** | Split media delivery (playback grant with verified HTTP `206 Range` vs. attachment download) *(Wave B1, archived `2026-12-21-split-media-delivery`)* | Owner-scoped `playback-grant` (`rendered` / `clean` / `poster`, cookie-free, `cross_origin="anonymous"`, `renew_after_sec`, `HTTP 206`) and `download-grant` (`attachment` with sanitized filename), HMAC-signed `/api/media/stream/{token}` with `O_NOFOLLOW` + job-existence check, R2 presigned disposition params, and `clean_video_available` live in `media_grants.py`, `routes.py`, `adapter.py`, `config.py`, and `main.py`. |
| **Remaining** | E2B worker direct manifest publication (`sandbox_worker.py`) | Remote worker output sync still relies on file `mtime`/`size` scanning rather than direct per-attempt manifest publication. |
| **Remaining** | Media engine precision & Reframer optimization | Integer `90,000 ticks/s` timeline, pinned identical font binaries between browser and worker, sequential low-res proxy decoding in `Reframer`, and crop-track reuse for text-only rerenders are not built. |
| **Implemented** | Curator discovery quality upgrades *(Wave B2, archived `2026-12-21-curator-context-and-boundary-alignment`)* | Bounded leading/trailing neighbor chunk overlap (`build_overlapping_transcript_chunks`), deterministic sentence/pause boundary alignment (`align_span_boundaries`) for mixed Indonesian + English speech, and mixed-language curation prompt guidance live in `curator.py`. |
| **Remaining** | Cursor/limit pagination on Assets Library API (`GET /jobs`, `GET /clips`) | Endpoints still return full lists without pagination. |

#### Recommended Wave Order & Branch Decision (Backend-First)

- **Branch Decision — Multi-Tool Modular Split (`platform/*` vs. `tools/clipper`) *(Decided 2026-12-21: Deferred)***: Founder chose to defer this refactor until adding a second tool, keeping focus on completing the two-engine Auto Clipper core first (Wave A -> Wave B -> Wave C).
- **Wave A — Two-Engine Core & Execution Isolation *(Completed)***:
  1. *(Done — Wave A1)* Separate worker process entrypoint from HTTP API + cross-process durable SSE events (PostgreSQL `job_events` + `LISTEN/NOTIFY`, archived `2026-12-21-separate-worker-and-durable-sse`).
  2. *(Done — Wave A2)* Two-engine / two-workflow split + separate entity state machines (independent per-clip export queue jobs, per-queue-item leases & locked manifest merges, frozen `clip_revisions`, `clip_exports` receipts, graceful Auto-Mode low-balance pause at `awaiting_selection`, and lightweight `subtitle_style` overrides, archived `2026-12-21-two-engine-clip-exports`).
- **Wave B — Media Delivery & Discovery Quality *(Completed; `#6` Playable Draft Preview parked 2026-12-21 until founder self-testing)***:
  1. *(Done — Wave B1)* Split media delivery (`#7`: anonymous/signed playback grants with verified HTTP `206 Range` + auto-renewal for rendered and clean raw clips vs. attachment download grants, archived `2026-12-21-split-media-delivery`).
  2. *(Done — Wave B2)* Curator discovery quality upgrades (`#10`: neighboring chunk context and tighter sentence/pause alignment for mixed Indonesian + English speech, archived `2026-12-21-curator-context-and-boundary-alignment`).
- **Wave C — Scale Hardening & Media Engine Precision**:
  7. Resumable/chunked upload pipeline with staging-to-immutable verification.
  8. E2B worker direct manifest publication (`sandbox_worker.py`, replacing `mtime`/`size` scan).
  9. Media engine precision (`90,000 ticks/s` integer timeline, pinned identical font binaries, sequential low-res Reframer proxy, crop-track reuse for text-only rerenders).
  10. Cursor/limit pagination for `GET /jobs` and `GET /clips`.

## Conclusion

All reconstruction decisions have been audited against founder rulings (`2026-12-20`): `D-012` is moved to Inactive, and `D-013` in [DECISIONS.md](../../static/DECISIONS.md) is the clean active baseline alongside `D-011` and [PRODUCT.md](../../living/PRODUCT.md). Rejected AI assumptions (strict `60m / 1 GiB / 1 active / 3 per day` intake caps, Auto-Export `3 of 5` cap, Quick-Fix `±3s` trim cap, and hard `max_clips = 5` default forcing) are explicitly struck from active scope, and deferred lifecycle/pricing policies (72-hour automatic deletion, `no_matches` free outcome, commercial rates, V1 exclusion removals, and auto-retry lease policy) are marked as parked. Active behavioral contracts for the core 6-block stabilization are archived in OpenSpec (`2026-12-21-reconstruct-6block-core`) and synced into `openspec/specs/`.
