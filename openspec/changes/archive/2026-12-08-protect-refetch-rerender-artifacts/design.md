# Design

## Context

`kizoven-api` runs pipeline blocks either in an ephemeral local `/tmp` workspace (`E2BSandboxComputeAdapter._run_ephemeral_vps_fetch`), inside an E2B sandbox worker (`app/compute/sandbox_worker.py`), or directly on a `JobWorkspace` (`LiveClipFetcherAdapter`, `LiveRendererAdapter`). See `proposal.md` for motivation and `docs/living/ARCHITECTURE.md` / `docs/static/DECISIONS.md` (`D-006`, `D-007`) for pipeline architecture. Currently, targeted refetch and single-clip rerender operations mutate final artifact paths directly before validation finishes and rely on implicit workspace state instead of staging and atomic promotion.

## Goals / Non-Goals

**Goals:**
- Hydrate existing `04_clips_raw.json` in ephemeral VPS single-clip `clip_fetcher` runs so merge-in-place preserves other clips, while skipping re-upload of untouched prerequisite artifacts.
- Isolate in-progress downloads, repairs, renders, and poster extractions in same-filesystem `.tmp_*` staging directories under `clips_raw/` and `output/` and promote via `os.replace` only after validation passes.
- Preserve previously published clip artifacts and manifests on targeted failure, and upload media files before JSON manifests during storage synchronization.
- Ensure `.tmp_*` staging subdirectories are invisible to `JobWorkspace.list_artifacts()`.

**Non-Goals:**
- Request-level DB locking or API/DB transaction ordering (`P1-1`) or `JobRunner` concurrent rerender serialization (`P1-2`).
- Compute sandbox cancellation or LLM failover hardening (`P1-3`).
- Downstream audio/concat/subtitle math edge cases (`P2-1`, `P2-2`) or frontend UI state (`UI / P0-2`).

## Decisions

### D1: Ephemeral VPS Manifest Hydration & Manifest-Last Sync Ordering (`adapter.py`, `sandbox_worker.py`)
- In `E2BSandboxComputeAdapter._run_ephemeral_vps_fetch`, record each fetched `req` from `adapter.required_artifacts` into `fetched_inputs: set[str]`. When `block_name == "clip_fetcher"` and `ctx.target_clip_id` is set and `storage.exists(ctx.job_id, "04_clips_raw.json")`, fetch `04_clips_raw.json` into `tmp_ws` without adding it to `fetched_inputs`, so the merged output manifest is still synced back to storage.
- Extend `_sync_workspace_artifacts_to_storage(ctx, storage, *, skip_files: set[str] | None = None)` and pass `skip_files=fetched_inputs` from `_run_ephemeral_vps_fetch` so untouched `01_meta.json` and `03_clips_plan.json` are not re-uploaded.
- In both `_sync_workspace_artifacts_to_storage` (`adapter.py`) and `_dirty_sync_to_storage` (`sandbox_worker.py`), sort candidate artifacts with key `(rel.endswith(".json"), rel)` so all non-JSON media files (`clips_raw/*`, `output/*`) upload before JSON manifests (`04_clips_raw.json`, `06_render_manifest.json`).
- **Rationale / Alternatives**: Returning the merged manifest only via memory would break `BlockAdapter.run()` workspace contracts. Sorting JSONs last guarantees storage readers never observe a manifest referencing an un-uploaded MP4/ASS/poster.

### D2: Same-Filesystem Staging for Raw Clip Acquisition (`clip_fetcher.py`)
- In `LiveClipFetcherAdapter.run`, when `ctx.target_clip_id` is set and `04_clips_raw.json` exists in workspace, pre-read existing `RawClipsArtifact` before running any fetch/heal work so a corrupt manifest fails fast before touching media files.
- In `_process_one`, wrap `_fetch_and_heal_clip` in `tempfile.TemporaryDirectory(dir=ctx.workspace.clips_raw_dir, prefix=f".tmp_fetch_{clip.clip_id}_")`. Target `staged_mp4 = stage_dir / f"{clip.clip_id}.mp4"`.
- Update `_acquire_clip_spans` to place multi-span part files (`{clip_id}_span_{idx}.mp4`) and `_fetch_external_section(..., clips_dir=target_mp4.parent)` inside `stage_dir` instead of `ctx.workspace.clips_raw_dir`.
- Only after `_fetch_and_heal_clip` returns a valid `ffprobe` duration does `_process_one` atomically publish `os.replace(staged_mp4, out_path)`.
- In `_process_one`'s exception handler, unlink stale `out_path` only when `ctx.target_clip_id is None` (non-targeted batch mode); when `ctx.target_clip_id` is set, leave existing published `clips_raw/<clip_id>.mp4` intact.
- **Rationale / Alternatives**: Staging under `/tmp` could cross filesystem mount boundaries and turn `os.replace` into `EXDEV`; keeping `.tmp_fetch_*` directly under `clips_raw/` guarantees atomic POSIX rename on the same filesystem.

### D3: Whole-Run Render Staging & Manifest-Last Promotion (`renderer.py`)
- In `LiveRendererAdapter.run`, pre-read existing `06_render_manifest.json` before rendering when `ctx.target_clip_id` is set and the artifact exists.
- Create one `tempfile.TemporaryDirectory(dir=ctx.workspace.output_dir, prefix=".tmp_render_")` per `run()` call and have `_render_single_clip(..., stage_dir=...)` write `.ass`, `.mp4`, and optional `.jpg` into `stage_dir`, passing safe POSIX relative paths (`stage_rel_dir = stage_dir.relative_to(ctx.workspace.job_dir).as_posix()`) into FFmpeg `cmd_runner` (`cwd=ctx.workspace.job_dir`).
- Return staged file paths alongside `RenderedClipItem` (whose `subtitle_path`, `output_path`, and `poster_path` always hold canonical `output/<clip_id>.*` paths or `None` on non-fatal poster failure).
- Only after all target clips succeed and `RenderManifestArtifact` (final or merged) is built in memory: iterate over staged items to atomically `os.replace` `.ass`, `.mp4`, and `.jpg` into `output/` (and unlink `output/<clip_id>.jpg` if `poster_path is None`), then atomically write `06_render_manifest.json` via `ctx.workspace.write_json_artifact`.
- **Rationale / Alternatives**: Staging one clip at a time and promoting immediately would still leave earlier clips overwritten if a later clip failed in a full render; whole-run staging makes full renders and single-clip rerenders uniformly atomic up to manifest commit. Temp dir names from `tempfile` (`[A-Za-z0-9_.-]`) avoid special FFmpeg filtergraph characters in `ass=output/.tmp_render_.../<clip_id>.ass`.

### D4: Exclude `.tmp_*` Directory Components from Artifact Listing (`workspace.py`)
- Update `JobWorkspace.list_artifacts()` to exclude any file whose relative path parts contain a component starting with `.tmp_` (`any(part.startswith(".tmp_") for part in rel_parts)`), in addition to the existing filename check.
- **Rationale / Alternatives**: Currently only `path.name.startswith(".tmp_")` is filtered, so files inside `.tmp_fetch_*` or `.tmp_render_*` subdirectories would otherwise be exposed during concurrent reads or left behind after crashes.

## Risks / Trade-offs

- **Peak disk usage during batch staging**: Staging all rendered outputs in `.tmp_render_*` briefly holds old and new `output/<clip_id>.mp4` files on disk simultaneously during reruns until `os.replace` completes → **Mitigation**: `TemporaryDirectory` cleans up immediately on exit, and individual rendered clips are compact vertical MP4s compared to source media.
- **Unlikely failure mid-promotion loop**: If an `os.replace` failed partway through promoting multiple clips in a same-directory rename, earlier clips in the loop would already be replaced → **Mitigation**: All files live on the same filesystem directory with pre-verified non-empty outputs, keeping promotion to fast metadata-only renames before writing `06_render_manifest.json`.
