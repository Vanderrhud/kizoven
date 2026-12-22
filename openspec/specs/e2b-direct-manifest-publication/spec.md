# e2b-direct-manifest-publication Specification

## Purpose

Replace filesystem `mtime`/`size` dirty-file scanning in the E2B sandbox worker with explicit, typed per-block manifest publication and optional attempt-scoped staging so remote compute publishes only validated block outputs in deterministic media-before-manifest order.

## Requirements

### Requirement: Explicit Per-Block Direct Manifest Publication

The E2B sandbox worker SHALL determine upload targets exclusively from the executed block's typed output manifest (`01_meta.json`, `02_transcript.json`, `03_clips_plan.json`, `04_clips_raw.json`, `04_crop_plan.json`, or `06_render_manifest.json`) without scanning workspace directories or persisting `.sync_<job_id>.json` `mtime`/`size` state files. Media files referenced by the manifest MUST upload strictly before the JSON manifest itself.

#### Scenario: Renderer publishes target clip media before manifest without uploading stray files
- **WHEN** the E2B sandbox worker executes `renderer` while stray temp files, `uploads/<filename>`, `_raw_audio.mp3`, and sibling clip files exist in the workspace
- **THEN** only the rendered clip's `.mp4`, `.ass`, optional `.jpg` poster (first) and `06_render_manifest.json` (last) are uploaded, and no `.sync_<job_id>.json` file is created

#### Scenario: Same-size or same-mtime overwrite still publishes directly
- **WHEN** a block overwrites an output file with the exact same byte size and mtime as a prior execution
- **THEN** direct manifest publication uploads the updated artifact and manifest unconditionally without skipping based on `mtime`/`size`

#### Scenario: Single-clip target scopes media uploads to that clip
- **WHEN** the sandbox worker runs `clip_fetcher` or `renderer` with `target_clip_id="clip_02"` while `clip_01` also exists in the workspace
- **THEN** only `clip_02`'s declared media files and the block's updated manifest are published

### Requirement: Strict Validation Against Dangling or Unsafe Manifest References

Before uploading a block's JSON manifest, the E2B sandbox worker MUST validate every referenced output path (`validate_artifact_rel_path`, non-private, non-`uploads/`, non-`_raw_audio.*`) and confirm required media files exist on disk, failing loudly without uploading the manifest if any required file is missing or unsafe.

#### Scenario: Missing media file blocks manifest publication
- **WHEN** `06_render_manifest.json` references `output/clip_01.mp4` but that file does not exist on disk
- **THEN** publication raises an error before uploading `06_render_manifest.json`

#### Scenario: Unsafe or traversal manifest path is rejected
- **WHEN** a block manifest references `../secret.mp4`, `uploads/source.mp4`, or `attempts/tok/file.mp4`
- **THEN** publication rejects the path and does not upload the manifest

### Requirement: Native Attempt-Scoped Staging and Structured Publication Receipt

`execute_sandbox_block` SHALL support an optional `attempt_token` (`--attempt-token` / `AUTOCLIPPER_ATTEMPT_TOKEN`) to stage declared block outputs under `attempts/<attempt_token>/` and return `manifest_artifact`, `published_artifacts`, `artifacts`, and `attempt_token` in `RESULT_MARKER`. `E2BSandboxComputeAdapter` MUST update `R2StorageAdapter`'s artifact cache only from non-staged published artifacts.

#### Scenario: Attempt-scoped sandbox execution stages outputs without polluting parent cache
- **WHEN** `execute_sandbox_block` runs with `attempt_token="lease_abc"` on R2 storage
- **THEN** declared outputs stage under `attempts/lease_abc/<rel>` in media-before-manifest order, the result payload includes `attempt_token`, `manifest_artifact`, and `published_artifacts`, and `E2BSandboxComputeAdapter` does not add staged `attempts/` paths into `R2StorageAdapter`'s parent artifact cache

#### Scenario: Post-render local raw clip cleanup stays scoped to sandbox disk
- **WHEN** `renderer` completes inside the E2B sandbox for `target_clip_id` (or a batch)
- **THEN** local sandbox disk removes only the rendered clip's `clips_raw/<clip_id>.mp4` file after upload succeeds, while leaving R2 `clips_raw/<clip_id>.mp4` intact for clean playback grants
