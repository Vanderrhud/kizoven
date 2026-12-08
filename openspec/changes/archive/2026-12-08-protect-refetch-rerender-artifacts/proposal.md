# Proposal

## Why

Refetch and single-clip rerender flows currently risk irreversible artifact loss or corruption in three places:

1. `E2BSandboxComputeAdapter._run_ephemeral_vps_fetch` (`kizoven-api/app/compute/adapter.py`) seeds its temporary `/tmp` workspace with only `adapter.required_artifacts` (`01_meta.json`, `03_clips_plan.json`) and never fetches existing `04_clips_raw.json`. When invoked for a targeted single-clip rerender (`ctx.target_clip_id` set), `LiveClipFetcherAdapter.run` misses its merge-in-place branch and overwrites `04_clips_raw.json` in storage with a single-clip manifest, dropping all other clips from the job.
2. `LiveClipFetcherAdapter` (`kizoven-api/app/blocks/clip_fetcher.py`) writes, unlinks, and heals directly against `clips_raw/<clip_id>.mp4` in the live workspace. If a targeted refetch fails during download, Tier 1 repair, Tier 2 audio injection, or `ffprobe` validation, previously published `clips_raw/<clip_id>.mp4` is deleted or corrupted.
3. `LiveRendererAdapter` (`kizoven-api/app/blocks/renderer.py`) overwrites `output/<clip_id>.ass` before FFmpeg executes and directs FFmpeg to write directly to `output/<clip_id>.mp4` and `output/<clip_id>.jpg`, corrupting previously published clip outputs if FFmpeg fails or is interrupted. Furthermore, `JobWorkspace.list_artifacts()` only skips top-level `.tmp_*` filenames rather than `.tmp_*` subdirectories, and storage upload sync (`_sync_workspace_artifacts_to_storage` and `_dirty_sync_to_storage`) iterates alphabetically, causing JSON manifests (`04_clips_raw.json`, `06_render_manifest.json`) to upload before the media files they reference.

## What Changes

- Fetch existing `04_clips_raw.json` into the temporary workspace in `E2BSandboxComputeAdapter._run_ephemeral_vps_fetch` when `block_name == "clip_fetcher"` and `ctx.target_clip_id` is set, skip re-uploading unmodified prerequisite inputs, and upload non-manifest media files before JSON manifests during storage sync (`_sync_workspace_artifacts_to_storage` and `_dirty_sync_to_storage`).
- Stage `LiveClipFetcherAdapter` per-clip downloads, multi-span intermediate parts, Tier 1 repairs, and Tier 2 audio injections inside a same-filesystem temporary staging directory under `clips_raw/`, pre-reading existing `04_clips_raw.json` when `target_clip_id` is set, and atomically promoting `clips_raw/<clip_id>.mp4` via `os.replace` only after `ffprobe` validation passes while preserving existing published files if a targeted refetch fails.
- Stage `LiveRendererAdapter` generated `.ass`, `.mp4`, and optional `.jpg` poster files inside a same-filesystem temporary staging directory under `output/`, pre-reading existing `06_render_manifest.json` when `target_clip_id` is set, validating outputs and constructing the final/merged `RenderManifestArtifact` before atomically promoting staged outputs and atomically writing `06_render_manifest.json`.
- Update `JobWorkspace.list_artifacts()` to exclude files inside any `.tmp_*` directory component.

### Out of Scope

- API/DB lock atomicity (`P1-1`), `JobRunner` concurrent rerender coordination (`P1-2`), compute/LLM cancellation and failover hardening (`P1-3`), downstream media edge cases (`P2-1`, `P2-2`), and frontend UI changes (`UI / P0-2`).

## Capabilities

### New Capabilities
- `refetch-rerender-artifact-safety`: Protects existing manifests and published clip artifacts during targeted refetch and rerender flows via ephemeral manifest hydration, same-filesystem staging, atomic promotion, manifest-last sync ordering, and `.tmp_*` directory exclusion.

### Modified Capabilities
- None.

## Impact

- Affected backend modules: `kizoven-api/app/compute/adapter.py`, `kizoven-api/app/compute/sandbox_worker.py`, `kizoven-api/app/blocks/clip_fetcher.py`, `kizoven-api/app/blocks/renderer.py`, and `kizoven-api/app/contracts/workspace.py` (see `docs/living/ARCHITECTURE.md` and `docs/static/DECISIONS.md` for architecture context).
- Affected tests: `kizoven-api/tests/test_compute_adapter.py`, `kizoven-api/tests/test_clip_fetcher.py`, `kizoven-api/tests/test_renderer.py`, and `kizoven-api/tests/test_contracts.py`.
