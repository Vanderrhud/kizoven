# Proposal: E2B Worker Direct Manifest Publication

## Why

`kizoven-api/app/compute/sandbox_worker.py` currently uploads E2B sandbox outputs to R2 via `_dirty_sync_to_storage`, which walks the entire workspace directory and compares `[st_size, st_mtime_ns]` against a local `.sync_<job_id>.json` file. Relying on filesystem `mtime`/`size` scans can miss same-size/same-tick overwrites, accidentally upload stray workspace files, and does not validate that every media file referenced by a block's manifest actually exists before publishing the manifest.

## What Changes

- Replace `_dirty_sync_to_storage` and `.sync_<job_id>.json` `mtime`/`size` scanning in `kizoven-api/app/compute/sandbox_worker.py` with explicit, typed direct manifest publication (`collect_block_output_artifacts` and `publish_block_outputs`) covering all six Auto-Clipper blocks (`ingestor`, `transcriber`, `curator`, `clip_fetcher`, `reframer`, `renderer`).
- Publish ONLY the exact output artifacts declared by each executed block's typed manifest (scoped to `target_clip_id` during single-clip exports/rerenders), uploading binary/media files strictly before their JSON manifest and failing loudly if a manifest references a missing media file or invalid/private path.
- Exclude `uploads/<safe_name>`, `_raw_audio.*`, and stray/unreferenced workspace files from upload without relying on `mtime`/`size` state files.
- Support optional `attempt_token` (`--attempt-token` / `AUTOCLIPPER_ATTEMPT_TOKEN`) directly in `sandbox_worker.py` so remote executions can stage declared outputs under `attempts/<attempt_token>/` cleanly alongside `AttemptStorage`, and return structured publication receipts (`manifest_artifact`, `published_artifacts`, `attempt_token`, plus backward-compatible `artifacts`) in `RESULT_MARKER`.
- Update `E2BSandboxComputeAdapter` in `kizoven-api/app/compute/adapter.py` to update `R2StorageAdapter`'s artifact cache strictly from published (non-staged) manifest receipts rather than workspace scans.

## Capabilities

### New Capabilities
- `e2b-direct-manifest-publication`: Explicit per-block, manifest-driven artifact publication and optional attempt-scoped staging in the E2B sandbox worker without filesystem `mtime`/`size` scanning.

### Modified Capabilities
<!-- Existing uploaded-media-isolation and job-runner-resilience guarantees are preserved and strengthened. -->

## Impact

- Remote Compute Worker & Adapter: `kizoven-api/app/compute/sandbox_worker.py`, `kizoven-api/app/compute/adapter.py`.
- Tests: `kizoven-api/tests/test_compute_adapter.py`, `kizoven-api/tests/test_e2b_publication.py` (new).
- Documentation: `docs/living/ARCHITECTURE.md`.
