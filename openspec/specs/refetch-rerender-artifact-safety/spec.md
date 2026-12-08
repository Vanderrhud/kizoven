# refetch-rerender-artifact-safety Specification

## Purpose

Ensures refetch and single-clip rerender pipelines never corrupt, delete, or overwrite previously published clip media or multi-clip manifests on partial failures or temporary workspace synchronization.

## Requirements

### Requirement: Preserve existing raw clip manifest during ephemeral VPS single-clip fetch
When an ephemeral VPS fetch executes `clip_fetcher` for a targeted `target_clip_id`, the adapter MUST hydrate any existing `04_clips_raw.json` from storage before execution so the existing manifest is merged in place rather than overwritten, and MUST NOT re-upload unmodified prerequisite inputs on completion.

#### Scenario: Targeted VPS single-clip fetch merges into existing manifest
- **WHEN** `04_clips_raw.json` already exists in storage with multiple clips and an ephemeral VPS fetch runs `clip_fetcher` with `target_clip_id` set
- **THEN** the ephemeral workspace downloads existing `04_clips_raw.json`, updates only the target clip entry in memory, uploads only the newly written target MP4 followed by the merged `04_clips_raw.json`, and does not re-upload unmodified `01_meta.json` or `03_clips_plan.json`

#### Scenario: Targeted VPS single-clip fetch with no prior manifest
- **WHEN** `04_clips_raw.json` does not exist in storage and an ephemeral VPS fetch runs `clip_fetcher` with `target_clip_id` set
- **THEN** execution succeeds without error and writes a valid `04_clips_raw.json` containing the fetched target clip

#### Scenario: Failed targeted VPS single-clip fetch preserves storage state
- **WHEN** an ephemeral VPS single-clip fetch raises an error during download or validation
- **THEN** existing `04_clips_raw.json` and raw clip media in storage remain unchanged and the ephemeral temporary directory is removed

### Requirement: Stage clip fetch outputs in a same-filesystem temp directory before publishing
The clip fetcher MUST stage per-clip downloads, multi-span intermediate parts, Tier 1 transcode repairs, and Tier 2 audio injections inside a same-filesystem staging directory under `clips_raw/` and atomically replace `clips_raw/<clip_id>.mp4` only after `ffprobe` validation succeeds.

#### Scenario: Failed targeted refetch preserves existing raw clip and manifest
- **WHEN** `clips_raw/clip_01.mp4` and `04_clips_raw.json` already exist and a refetch with `target_clip_id="clip_01"` fails during download, repair, or `ffprobe` validation
- **THEN** previously published `clips_raw/clip_01.mp4` and `04_clips_raw.json` remain intact and the temporary staging directory is cleaned up

#### Scenario: Successful targeted refetch atomically replaces raw clip and merges manifest
- **WHEN** a refetch with `target_clip_id="clip_01"` produces a validated clip in staging
- **THEN** `clips_raw/clip_01.mp4` is atomically replaced via `os.replace`, `04_clips_raw.json` preserves all other existing clips while merging `clip_01`, and the staging directory is removed

#### Scenario: Non-targeted multi-clip fetch isolates failed clips while promoting healthy clips
- **WHEN** a non-targeted `clip_fetcher` run processes multiple clips and one clip fails all healing tiers while another clip succeeds
- **THEN** healthy clips are atomically promoted into `clips_raw/`, any stale non-targeted output for the failed clip is removed and recorded in `skipped_clips`, and staging directories are cleaned up

### Requirement: Stage rendered MP4, ASS, and poster outputs before switching the render manifest
The renderer MUST stage `.ass` subtitles, `.mp4` video, and `.jpg` poster files inside a same-filesystem staging directory under `output/`, validate all target outputs, and atomically promote staged files via `os.replace` before atomically updating `06_render_manifest.json`.

#### Scenario: Failed single-clip rerender leaves published outputs and manifest untouched
- **WHEN** published `output/clip_01.ass`, `output/clip_01.mp4`, `output/clip_01.jpg`, and `06_render_manifest.json` exist and a rerender with `target_clip_id="clip_01"` fails (FFmpeg non-zero exit or empty MP4)
- **THEN** previously published `output/clip_01.*` files and `06_render_manifest.json` remain unchanged and the staging directory is removed

#### Scenario: Multi-clip render failure on a later clip leaves no published outputs overwritten
- **WHEN** a full render of multiple clips succeeds on `clip_01` in staging and fails on `clip_02`
- **THEN** no staged outputs for `clip_01` or `clip_02` are promoted to `output/`, `06_render_manifest.json` is not updated, and the staging directory is cleaned up

#### Scenario: Successful rerender promotes files before switching manifest with canonical paths
- **WHEN** rendering succeeds for all target clips
- **THEN** staged `.ass`, `.mp4`, and `.jpg` files are atomically moved via `os.replace` into `output/`, `06_render_manifest.json` references canonical `output/<clip_id>.*` paths (never `.tmp_*` staging paths) and preserves non-targeted clips, and the staging directory is removed

#### Scenario: Successful rerender with non-fatal poster failure clears stale poster
- **WHEN** clip MP4 rendering succeeds, poster extraction fails non-fatally (`poster_path=None`), and an older `output/<clip_id>.jpg` existed on disk
- **THEN** `.ass` and `.mp4` are promoted, stale `output/<clip_id>.jpg` is deleted so disk state matches `poster_path: null` in `06_render_manifest.json`, and the staging directory is removed

### Requirement: Exclude staging directories from workspace listing and sync media before manifests
Workspace artifact discovery MUST exclude files inside `.tmp_*` staging subdirectories, and storage sync helpers MUST upload non-manifest media artifacts before uploading JSON manifest files.

#### Scenario: Workspace listing ignores files inside .tmp_* staging subdirectories
- **WHEN** files exist inside `clips_raw/.tmp_fetch_.../` or `output/.tmp_render_.../`
- **THEN** `JobWorkspace.list_artifacts()` omits those staging files while continuing to list published artifacts

#### Scenario: Storage sync uploads media files before JSON manifests
- **WHEN** both new/updated media files (`clips_raw/*`, `output/*`) and JSON manifests (`04_clips_raw.json`, `06_render_manifest.json`) are synced by `_sync_workspace_artifacts_to_storage` or `_dirty_sync_to_storage`
- **THEN** all non-manifest media files are uploaded to storage before any `.json` manifest file is uploaded
