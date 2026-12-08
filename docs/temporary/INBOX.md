# Inbox

> A holding area for ideas and findings. Neither decisions nor plans. Review whenever a feature is completed.

## New

### P0 — Security & Data-Loss Prevention

- 2026-12-08 — [P0-1] Security: path & SSRF hardening (kizoven-api/app/api/routes.py, app/blocks/ingestor.py): restrict uploaded_media path resolution to job upload namespace, isolate local PUT /upload from generated artifacts, and block/validate caption HTTP redirects against SSRF.
- 2026-12-08 — [P0-3] Artifact overwrite protection on refetch/rerender (kizoven-api/app/compute/adapter.py, app/blocks/clip_fetcher.py, app/blocks/renderer.py): fetch existing 04_clips_raw.json before VPS single-clip rerender to avoid overwriting other clips, stage targeted refetch in temp dir before replacing published raw MP4, and stage rerender MP4/ASS before switching manifest.

### P1 — State Integrity, Concurrency & Resource Leaks

- 2026-12-08 — [P1-1] API & DB atomicity (kizoven-api/app/api/routes.py, app/storage/db.py): serialize DELETE vs enqueue on job row, lock/narrow clip PATCH so concurrent edits do not overwrite fields or revert render_status, and commit rerender state + queue enqueue atomically.
- 2026-12-08 — [P1-2] JobRunner resilience (kizoven-api/app/orchestrator/runner.py): fix concurrent single-clip rerender override race, add missing dispatcher wake-up after sync run_all/run_block, prevent stranded queued job on run_block prerequisite failure, prevent drain_queue_once backlog over-claiming before sandbox slot reservation, handle silent manifest errors leaving rerendered clips stuck in rendering, and scope multi-worker startup_recover leases (deferrable while single-worker).
- 2026-12-08 — [P1-3] Compute & LLM adapter resilience (kizoven-api/app/compute/adapter.py, app/llm/adapter.py): shield E2B sandbox factory against cancellation leaks, retain LocalComputeAdapter semaphore until worker thread exits on cancel, surface sandbox kill() failures in cancel_job, parse JSON before markdown-fence regex in extract_json_dict, and validate non-dict LLM response envelopes as ValueError for failover.

### P2 — Media Pipeline Edge Cases

- 2026-12-08 — [P2-1] Ingestor, transcriber & curator edge cases (kizoven-api/app/blocks/ingestor.py, transcriber.py, curator.py): wrap json3 caption parsing so null timestamps do not abort ingestion, reject untimed Deepgram channel alternatives instead of compressing into 0..0.1s, isolate _raw_audio.* downloads in per-attempt temp dirs, compute curator anti-overlap on actual span unions instead of outer envelopes, and merge overlapping/duplicate candidate spans before duration checks.
- 2026-12-08 — [P2-2] Fetcher, reframer & renderer edge cases (kizoven-api/app/blocks/clip_fetcher.py, reframer.py, renderer.py): fail instead of fetching all clips when selected_clip_ids matches nothing, allow video-only multi-span concat before Tier 2 audio repair, intersect words/speaker intervals per span instead of clamping unmapped ends to 0/clip_dur, and validate per-part physical duration on multi-span stitches.

### Parked — Frontend / UI

- 2026-12-08 — [UI / P0-2] Clipper UI edit & rerender safety (kizoven-app/src/components/clipper/): handle deduplicated createJob responses before upload/enqueue/delete, send single rerenderClip request instead of PATCH-then-rerender so required_blocks delta is preserved, preserve saved word_edits outside active trim window, stabilize ClipQuickEditDrawer onClose callback to prevent SSE reloads wiping drafts, serialize SSE vs fallback polling with stale-response cancellation, and surface retryable errors when 03_clips_plan.json fails to load in review pause.

### Parked — Product, Auth & Infrastructure

- 2026-12-06 — Investigate authentication, API authorization, and job ownership enforcement.
- 2026-12-06 — Investigate backend integration for account management and credits.
- 2026-12-07 — Evaluate dedicated yt-dlp proxy (YTDLP_PROXY) for live SaaS launch (external URL probing is routed through E2B sandbox for pre-production).
- 2026-12-06 — Evaluate hosting providers and deployment topology.
- 2026-12-06 — Verify project setup, build, and testing instructions in a clean development environment.
- 2026-12-06 — Evaluate Image Upscaler architecture.

## In Progress
