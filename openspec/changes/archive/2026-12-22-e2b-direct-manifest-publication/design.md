# Design: E2B Worker Direct Manifest Publication

## Context

See `proposal.md` for motivation. `kizoven-api/app/compute/sandbox_worker.py` currently uses `_dirty_sync_to_storage` + `.sync_<job_id>.json` (`[st_size, st_mtime_ns]`) to upload workspace files to R2. Meanwhile, Wave A introduced attempt-scoped artifact staging (`attempts/<lease_token>/`) and `AttemptStorage` in `runner.py`, and Wave B1 relies on keeping `clips_raw/<clip_id>.mp4` in R2 for clean playback grants.

## Goals / Non-Goals

**Goals:**
- Replace `mtime`/`size` directory scanning with explicit manifest-driven publication for all 6 blocks (`ingestor`, `transcriber`, `curator`, `clip_fetcher`, `reframer`, `renderer`).
- Guarantee media-before-manifest upload ordering and fail loudly on missing or unsafe manifest references.
- Support optional `attempt_token` natively in `sandbox_worker.py` (CLI + env + Python API) alongside `AttemptStorage`.
- Prevent `E2BSandboxComputeAdapter` from polluting `R2StorageAdapter`'s parent job artifact cache with uncommitted attempt-staged files.

**Non-Goals:**
- Changing the 6 block schemas (`01_meta.json` .. `06_render_manifest.json`) or changing local `LocalComputeAdapter` execution flow.
- Altering E2B template dependencies or sandbox lifecycle/timeout management.

## Decisions

1. **Typed Per-Block Output Collector (`collect_block_output_artifacts`)**
   - Maps `block_name` -> typed manifest & referenced media files:
     - `ingestor` -> `01_meta.json` (`MetaArtifact`): optional `meta.audio_path`, `meta.caption_path` (when non-empty, not in `skip_files`, not `uploads/`, not `_raw_audio.*`). If an optional field points to a non-existent file, validate clearly (for `audio_path`/`caption_path`, only include if non-empty and verify file exists when specified — wait: what if `StubIngestorAdapter` sets `audio_path="01_audio.mp3"` or `None`? Let's check: `StubIngestorAdapter` writes `01_audio.mp3`! And if `audio_path` is set on `MetaArtifact` and is a relative artifact path outside `uploads/`, verify the file exists!).
     - `transcriber` -> `02_transcript.json` (`TranscriptArtifact`).
     - `curator` -> `03_clips_plan.json` (`ClipsPlanArtifact`).
     - `clip_fetcher` -> `04_clips_raw.json` (`RawClipsArtifact`): each `item.raw_path` (filtered to `item.clip_id == target_clip_id` when `target_clip_id` is set). Every selected `raw_path` MUST exist as a file.
     - `reframer` -> `04_crop_plan.json` (`CropPlanArtifact`).
     - `renderer` -> `06_render_manifest.json` (`RenderManifestArtifact`): for each `item` in `outputs` (filtered to `target_clip_id` when set), `item.output_path` (required), `item.subtitle_path` (required), and `item.poster_path` (required if not `None`).
   - Every collected path passes `validate_artifact_rel_path`, must NOT satisfy `is_private_job_path`, must NOT start with `uploads/` or `_raw_audio.`, and must NOT be in `skip_files`.
   - Returns `(ordered_artifacts, manifest_rel)` with deduplicated media paths strictly BEFORE `manifest_rel`.

2. **Direct Publication Helper (`publish_block_outputs`)**
   - Calls `collect_block_output_artifacts(...)` to validate all files exist on disk before performing any upload.
   - Uploads each artifact in exact order (`media` first, `manifest` last):
     - If `attempt_token` is provided and `storage` is not already an attempt-staging adapter (no `token` attribute / not `AttemptStorage`): calls `storage.stage_attempt_file(job_id, attempt_token, rel, local_file)` when `storage.backend_name == "r2"`.
     - Otherwise (standard `R2StorageAdapter` or `AttemptStorage`): calls `storage.save_file(job_id, rel, local_file)` when `storage.backend_name == "r2"` (note: for `AttemptStorage`, `storage.save_file` stages into `attempts/<token>/` regardless of backend!).
   - After `renderer` publication succeeds, unlinks only the rendered clip's `clips_raw/{clip_id}.mp4` on the E2B sandbox local disk (filtered to `target_clip_id` when set), never deleting `clips_raw` from R2.
   - Returns `{"manifest_artifact": manifest_rel, "published_artifacts": ordered, "staged": bool(attempt_token or hasattr(storage, "staged_files")), "attempt_token": attempt_token}`.

3. **Adapter Cache Hygiene (`compute/adapter.py`)**
   - In `E2BSandboxComputeAdapter._run_block_inside_sandbox`:
     - Pass `AUTOCLIPPER_ATTEMPT_TOKEN` if present on `ctx` or env when invoked in attempt-scoped mode.
     - Update `R2StorageAdapter.update_artifact_cache(ctx.job_id, ...)` ONLY when `not parsed.get("staged")` using `parsed.get("published_artifacts") or parsed.get("artifacts")`, filtering out any private/attempt paths defensively.

4. **Test Migration (`test_compute_adapter.py` + `test_e2b_publication.py`)**
   - Update `test_sandbox_worker_uploads_media_before_manifests` in `test_compute_adapter.py` to test `publish_block_outputs` directly.
   - Add dedicated `kizoven-api/tests/test_e2b_publication.py` covering all 6 blocks, single-clip scoping, same-size/same-mtime overwrite publication, stray-file exclusion, missing-media fail-loud, unsafe-path rejection, native `attempt_token` staging, `AttemptStorage` integration, post-render local-only raw cleanup, and `E2BSandboxComputeAdapter` cache hygiene.

## Risks / Trade-offs

- **Stub adapter parity**: Any block adapter (live or stub) MUST write the files declared in its typed manifest. Checking `StubIngestorAdapter` / `StubClipFetcherAdapter` / `StubRendererAdapter` ensures all stubs already satisfy this invariant (and fails loudly if any stub or live block ever violates its own manifest contract!).
