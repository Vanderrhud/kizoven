# Tasks: E2B Worker Direct Manifest Publication

## 1. Direct Manifest Publication & Attempt Staging in Sandbox Worker

- [x] 1.1 Replace `_dirty_sync_to_storage` and `.sync_<job_id>.json` in `kizoven-api/app/compute/sandbox_worker.py` with typed `collect_block_output_artifacts(...)` and `publish_block_outputs(...)` covering all six blocks (`ingestor`, `transcriber`, `curator`, `clip_fetcher`, `reframer`, `renderer`), enforcing media-before-manifest ordering, strict path/existence validation, `target_clip_id` scoping, and post-render local-only raw clip cleanup; verify unit tests pass.
- [x] 1.2 Add optional `attempt_token` (`--attempt-token` / `AUTOCLIPPER_ATTEMPT_TOKEN`) support to `execute_sandbox_block` and `main()` in `kizoven-api/app/compute/sandbox_worker.py`, returning `manifest_artifact`, `published_artifacts`, `staged`, `attempt_token`, and backward-compatible `artifacts` in `RESULT_MARKER`; verify attempt-scoped and `AttemptStorage` tests pass.

## 2. E2B Compute Adapter Cache Hygiene, Tests & Documentation

- [x] 2.1 Update `E2BSandboxComputeAdapter._run_block_inside_sandbox` in `kizoven-api/app/compute/adapter.py` to update `R2StorageAdapter`'s artifact cache strictly from non-staged `published_artifacts` (filtering out private/attempt paths), and update `test_sandbox_worker_uploads_media_before_manifests` in `kizoven-api/tests/test_compute_adapter.py` to test direct publication.
- [x] 2.2 Add comprehensive tests in `kizoven-api/tests/test_e2b_publication.py` covering all six blocks, single-clip scoping, same-size/same-mtime overwrite publication, stray-file exclusion, missing-media fail-loud, unsafe/traversal path rejection, `attempt_token` staging, `AttemptStorage` integration, post-render local-only raw cleanup, and R2 cache hygiene; document E2B direct manifest publication in `docs/living/ARCHITECTURE.md`.

## 3. Verification

- [x] 3.1 Run `kizoven-api/tests/test_e2b_publication.py`, `kizoven-api/tests/test_compute_adapter.py`, the full `kizoven-api` pytest suite against `autoclipper_test`, and `openspec validate --all --strict`, confirming zero failures.

## Workflow follow-up

- Archive the change via `openspec archive` after verification passes and commit locally on `feat/reconstruct-6block-core`.
