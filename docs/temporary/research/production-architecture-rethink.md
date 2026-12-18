---
date: 2026-12-15
expires: 2027-01-15
for: Consolidated single-source tracker of approved reconstruction decisions, open founder items, retained technical contracts from Codex Runs #1-#5, and the phased execution roadmap
---

# Kizoven Master Reconstruction & Decision Tracker

> Use [Project HQ](https://app.notion.com/p/43a77ea3e81a819c949cd95440696a4f) for current milestones, work items, and pending management decisions. Sections 3–4 retain the historical technical audit and guardrails. Check current code, active decisions, and OpenSpec for implementation and approved behavior.

## Question

How should Kizoven resolve its competing plans, track what is already locked versus what still awaits founder approval, retain essential technical contracts from the Codex architecture/product/player audits, and execute a sane, runnable reconstruction without stalling?

## Findings

### 1. Approved Decisions & Direction (Locked `2026-12-15`)

All commitments below are approved by the founder and anchored by `D-011` and `D-012` in [DECISIONS.md](../../static/DECISIONS.md):

| # | Area | Locked Commitment |
| --- | --- | --- |
| **1** | **Architecture & rollout (`D-012`)** | Keep the three apps (`kizoven-web`, `kizoven-app`, `kizoven-api`), PostgreSQL, and the six-block processing responsibilities (`D-002`, `D-005`, `D-006`). Use sequential, additive changes and run **one execution worker** during founder self-testing with DB-backed job ownership leases and attempt-fenced artifact publication. Reject ground-up dual-writer rewrites. |
| **2** | **Launch content scope (`D-011`)** | Revise prior `6C` gate: launch for **speech-led highlights** plus **narrated hybrid tutorials/demos** that stand on speech. Reject pure visual-only/silent inputs cleanly at zero net charge until Milestone 3. Remove temporary Canvas Upscaler creation while keeping owner-scoped read/download access for prior local images. |
| **3** | **Intake bounds (`1A`)** | Direct File Upload as first-class alongside Public YouTube VODs and direct HTTPS video file URLs behind independent feature switches. Pre-launch bounds: **10s–60m, 1 GiB, 1 active discovery per account, 3 discoveries per account per day** (operator-adjustable for self-testing). Metadata probe first, bounded acquisition after quote confirmation, and seal one verified input and audio track per job. |
| **4** | **Output quality & Auto-Export (`2C`)** | Default path produces **playable drafts** first; offer opt-in bounded **Auto-Export** (up to 3 clips from up to 5 drafts) bound to an explicit user/rate/expiry/max-credit ceiling on the same export path. Keep drafts if export cannot start. **V1 includes both `720p` and honest `1080p`** (offer `1080p` only when source resolution/crop supports it — never upscale `720p`). |
| **5** | **Credit settlement (`D-010`, `3A`)** | Keep immediate integer credit debit + idempotent refunds (no `reserve/capture/release` rewrite). Debit measured discovery after sealing; valid **zero-match** discovery refunds in full (rate-limited/capped). Saving draft edits and re-downloading existing exports are free; media-changing re-exports use normal render pricing. |
| **6** | **Quick-Fix Editor scope** | Corrective polish only (no multitrack studio or multi-hour proxy timeline): same-language STT typo word/cue fixes, caption toggle/style/placement, smart crop (`auto`/`smart_crop`) vs `fit_full_frame`, plus **bounded ±3s per-edge boundary nudges** snapped to reliable word/cue boundaries. Save revisions independently of payment; freeze settings at export confirmation. |
| **7** | **Pre-launch retention promise** | One uniform configurable **72-hour project window** for editing and downloads starting when drafts become available, displaying exact expiry timestamps. Protect active inputs until work settles; reject expired work cleanly and run durable cleanup. |
| **8** | **Validation & commercialization path** | **No external 10-creator invite pilot** — the founder will **self-test end-to-end** on own staging/EC2 infrastructure (using operator credits) until quality, reliability, UI polish, and unit costs pass; then wire **1 prepaid credit pack** + public signup + production hosting/domain for public launch. |
| **9** | **Account deletion policy** | Implement **real permanent account & workspace data hard delete** in `kizoven-api` so the Privacy Policy promise stays truthful (do not weaken copy to deactivation-only). |
| **10** | **Target languages (Mixed ID + EN)** | Support and evaluate **mixed Indonesian and English** content across UI copy, speech-to-text accuracy, highlight curation, and subtitle rendering. |
| **11** | **Full UI overhaul before launch** | Current UI on `main@cafe65b` is not launch-ready; rebuild and polish UI on top of the unified Auto Clipper & Quick-Fix flow in Phase 4 (and finalize before public launch) instead of patching legacy UI twice. |

### 2. Decisions Still Pending Founder Approval or Discussion

#### 2A. Needs Founder Confirmation Before Baseline Cleanup / Coding

- [x] **Cleanup of legacy design docs & Git branches (Done 2026-12-15)**: Deleted `frontend/redesign` and `brainstorming/frontend`; preserved `DESIGN-PROGRESS.md`, `DESIGN-SPECIFICATION.md`, and `MASTER-UI-UX-DESIGN-PARAMETERS.md` outside `docs/living/` at `/root/kizoven-archive/design-docs/` as UI/UX reference material for the Phase 4 redesign.
- [x] **Clean baseline health verification (Done 2026-12-15)**: Verified `kizoven-api` pytest against disposable `autoclipper_test`, `kizoven-app` and `kizoven-web` quality checks, unit tests, and production builds, plus strict OpenSpec validation on `main@cafe65b`.

#### 2B. Explicitly Deferred Until Self-Testing & Pre-Launch Evidence (Zero Rework Required Now)

- [ ] Commercial credit pack sizes, payment gateway provider (e.g., QRIS/Stripe), currencies, and discounts.
- [ ] Final commercial credit rates and any promotional free re-export allowance (`D-010` open boundary).
- [ ] Retention windows beyond 72 hours or separate paid storage tiers.
- [ ] Final commercial hosting vendor, cloud region, multi-worker fleet scaling, dedicated `YTDLP_PROXY` budget, and provider swaps.
- [ ] Pure visual-only/silent AI discovery, subtitle translation/dubbing, Brand Kit, and GPU Image/Video Upscaling (Milestone 3).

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

- **Parameter Progressive Disclosure & V1 Exclusions**: Keep simple Quick Defaults upfront (`input`, optional default account preset, `Find clips` + bounded Auto-Export toggle, `Export recommended clips`), optional Advanced Project settings (`search_window`, verified `audio_track`, `goal`/`focus`, `speech_hints` + glossary, `length_preference`, `candidate_limit` without forced `min_clips`, `aspect_ratio`, `framing`, `caption_mode`/`style`/`placement`, `audio_treatment`, honest `quality` `720p`/`1080p`), and Quick-Fix Corrective Polish on durable revisions. Explicitly **exclude** from V1: multitrack/4h editing proxies, thumbnail sprite sheets, waveform timelines, forced `min_clips`, virality sliders, mandatory keyword matching, multi-span cuts, split-screen, keyframed crops, auto-remove silence/filler, translation/dubbing, custom fonts, background music mixing, and raw codec/bitrate/model selectors.
- **Media Player & Clean Preview Delivery**: Use one thin headless controller over native HTML5 `<video>` (no third-party playback framework in V1), enforce a single active decoder across draft review, gallery, and Assets, support `playsInline` and mobile `375px` layouts, issue separate playback grants (`crossOrigin="anonymous"` to R2 with verified HTTP `206 Range` and auto-renewal) vs attachment downloads, and stream lightweight clean short candidate slices for Quick-Fix previews.
- **WYSIWYG Parity & Data Safety**: Standardize on an integer `90,000 ticks/s` source timeline, unify word-span boundary inclusion between editor and renderer, use deterministic even-aligned integer crop math, pin identical font binaries across browser and worker images, use a deterministic light blur recipe for `fit_full_frame`, enforce `expected_head_revision_id` (`409` multi-tab conflict protection), publish worker manifests directly, protect active artifacts via tombstones/pinning during deletion, paginate Assets Library summaries, and keep internal frontend media boundaries clean (`src/lib/media/`, `src/components/media/`, `src/features/clipper/editor/`) for future tool reuse.

### 5. Milestones, Execution Order & Anti-Chaos Operating Rules

1. **Milestones**:
   - *Milestone 1 — Clean Baseline & Shippable Auto Clipper Core* (Upscaler creation removed while preserving prior local downloads, real account hard delete + aligned pricing/privacy copy, reliable upload + behind-switch URLs, playable drafts + bounded Auto-Export + Quick-Fix, verified `720p` & honest `1080p` export, and rebuilt workspace/landing UI on the new flow).
   - *Milestone 2 — Founder Self-Testing Validation, Commerce & Public Launch* (rigorous founder self-testing across Indonesian & English videos, reliability/unit-cost verification, final UI visual QA + 1 prepaid credit pack + Google OAuth/abuse controls + production hosting/domain).
   - *Milestone 3 — Multi-Tool Expansion* (starts only after Milestone 2 passes: server-backed Image Upscaling → Video Upscaling + parked visual-only discovery).
2. **Six Sequential Implementation Phases** (each phase runs through one active OpenSpec change and leaves the system buildable and verified):
   - *Phase 1*: Remove Image Upscaler creation/marketing surfaces (preserve user-scoped local download access), implement real account hard delete (`DELETE /account` + cascading/object cleanup), and fix `subscription` copy in public pricing pages.
   - *Phase 2*: Execution ownership (`startup_recover` lease expiry, DB job lease + heartbeat, attempt-fenced staging & publication, single-executor safe drain, billing reconciliation).
   - *Phase 3*: Seal intake & quote binding (staging-to-immutable upload first, source quality & track locking, independent URL connector switches & bounded acquisition).
   - *Phase 4*: Playable candidate slices, durable Quick-Fix persistence (`expected_head_revision_id`, ±3s snapped edge nudge), playback grant + Range delivery, per-clip verified `720p` + honest `1080p` export, and full UI overhaul on the unified Auto Clipper + Quick-Fix experience (desktop & `375px` mobile verified).
   - *Phase 5*: Discovery quality & lifecycle (`no_matches` free outcome, drop forced `min_clips`, bounded sentence/pause alignment evaluated on mixed **Indonesian + English** test footage, exclude uncertain cuts from Auto-Export, enforce 72h expiry).
   - *Phase 6*: Founder self-testing end-to-end cost & reliability instrumentation, 1 prepaid credit pack + payment gateway + OAuth/production hosting + multi-worker dispatch only when measured bottlenecks require it.
3. **Anti-Chaos Operating Rules**:
   - Founder owns product promises and approved baseline decisions; reopen only on real test or cost evidence.
   - Follow the [Operating Protocol](https://app.notion.com/p/43a77ea3e81a8131b57fe8bbab4f9715) for OpenSpec sequencing and backlog intake.
   - Codex provides implementation + verification evidence across builds, happy paths, and failure recovery.
   - Measure usable drafts, exports completed, failures, and API/compute cost at every test batch.

## Conclusion

All reconstruction decisions (including `1080p` in V1, real account hard delete, mixed Indonesian + English scope, founder self-testing, and full UI overhaul on the new Clipper flow), pending cleanup items, deferred items, verified codebase findings, retained technical contracts, and phased execution steps are now synchronized here and reflected in [DECISIONS.md](../../static/DECISIONS.md) (`D-011`, `D-012`) and [PRODUCT.md](../../living/PRODUCT.md). No application code or OpenSpec contracts have been modified yet.
