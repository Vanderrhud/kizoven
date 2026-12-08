# Tasks

## 1. Workspace Listing & Storage Sync Ordering

- [x] 1.1 Update `JobWorkspace.list_artifacts()` in `kizoven-api/app/contracts/workspace.py` to exclude files located inside any `.tmp_*` path component and verify with unit tests in `kizoven-api/tests/test_contracts.py` (`pytest tests/test_contracts.py`).
- [x] 1.2 Add `skip_files` support and sort non-manifest media files before `.json` manifests in `_sync_workspace_artifacts_to_storage` (`kizoven-api/app/compute/adapter.py`) and `_dirty_sync_to_storage` (`kizoven-api/app/compute/sandbox_worker.py`), verifying upload order in `kizoven-api/tests/test_compute_adapter.py`.

## 2. Ephemeral VPS Single-Clip Manifest Preservation

- [x] 2.1 Update `E2BSandboxComputeAdapter._run_ephemeral_vps_fetch` in `kizoven-api/app/compute/adapter.py` to hydrate existing `04_clips_raw.json` when `block_name == "clip_fetcher"` and `ctx.target_clip_id` is set, while skipping re-upload of untouched prerequisite inputs (`fetched_inputs`), and verify merge preservation, no-prior-manifest behavior, and failure non-mutation in `kizoven-api/tests/test_compute_adapter.py` (`pytest tests/test_compute_adapter.py`).

## 3. Staged Raw Clip Refetch & Atomic Promotion

- [x] 3.1 Update `LiveClipFetcherAdapter` in `kizoven-api/app/blocks/clip_fetcher.py` to pre-read existing `04_clips_raw.json` when `target_clip_id` is set, stage downloads/parts/repairs/audio healing inside `.tmp_fetch_<clip_id>_*` under `clips_raw/`, atomically publish `clips_raw/<clip_id>.mp4` via `os.replace` only after `ffprobe` validation, and preserve existing published files on targeted failure; verify targeted failure preservation, targeted success merge, and Tier 3 isolation in `kizoven-api/tests/test_clip_fetcher.py` (`pytest tests/test_clip_fetcher.py`).

## 4. Staged Render Output & Manifest-Last Commit

- [x] 4.1 Update `LiveRendererAdapter` in `kizoven-api/app/blocks/renderer.py` to pre-read existing `06_render_manifest.json` when `target_clip_id` is set, stage `.ass`, `.mp4`, and optional `.jpg` outputs inside `.tmp_render_*` under `output/`, build `RenderManifestArtifact` with canonical `output/<clip_id>.*` paths, promote staged outputs atomically via `os.replace` (clearing stale `.jpg` on `poster_path=None`), and commit `06_render_manifest.json` last; verify single-clip failure preservation, multi-clip rollback safety, canonical manifest promotion, and stale poster cleanup in `kizoven-api/tests/test_renderer.py` (`pytest tests/test_renderer.py`).

## 5. End-to-End Backend Verification

- [x] 5.1 Run the full `kizoven-api` pytest suite outside the sandbox (`cd /root/kizoven/kizoven-api && .venv/bin/python -m pytest -q`) and confirm all existing and new tests pass cleanly.
- [x] 5.2 Run `openspec validate protect-refetch-rerender-artifacts --strict` and verify implementation completeness via OpenSpec verification before archiving.

## Workflow follow-up

- Update `/root/kizoven/docs/temporary/INBOX.md` to remove completed `[P0-3]`.
- Archive the change with `openspec archive` and commit locally on `main` (without pushing).
