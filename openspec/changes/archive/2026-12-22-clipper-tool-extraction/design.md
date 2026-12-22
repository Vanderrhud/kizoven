# Design: Clipper Tool Extraction and Full Boundary Enforcement (S2)

## Context

Stage S1 moved shared platform packages into `app/platform/*` and introduced `ToolRegistry` (`D-014`). Remaining legacy top-level packages under `kizoven-api/app/` are `api/`, `blocks/`, `compute/`, `contracts/`, `orchestrator/`, and `storage/`. See `proposal.md` for scope and motivation.

## Goals / Non-Goals

**Goals:**
- Consolidate all Video Clipper code into `app/tools/clipper/` and move shared `media_grants.py` into `app/platform/storage/media_grants.py`.
- Leave `kizoven-api/app/` with only `main.py`, `worker.py`, `assets/`, `models/`, `platform/`, and `tools/` (zero legacy top-level packages, zero shims).
- Expand `tests/test_architecture_boundaries.py` to enforce tool-to-tool and entrypoint isolation via AST analysis.
- Keep every HTTP URL, JSON schema, PostgreSQL table, E2B bundle invariant, and CLI command (`uvicorn app.main:app`, `python -m app.worker`) unchanged.

**Non-Goals:**
- Splitting `Settings`, generalizing `JobRepository` or E2B `compute/`, or adding a second tool (`D-011`, `D-014`).
- Moving `kizoven-api/app/assets/` or `kizoven-api/app/models/` binary asset folders.
- Any frontend changes in `kizoven-app/` or `kizoven-web/`.

## Decisions

1. **Final `kizoven-api/app/` Layout**
   - `app/platform/storage/media_grants.py` (moved from `app/api/media_grants.py` — depends only on `app.platform.storage.workspace` and provides `MediaCORSMiddleware` + HMAC range streaming).
   - `app/tools/clipper/`:
     - `blocks/{__init__,base,clip_fetcher,curator,ingestor,reframer,renderer,stubs,transcriber}.py`
     - `compute/{__init__,adapter,sandbox_worker}.py` and `compute/e2b_template/{__init__.py,Dockerfile,manage_template.py}`
     - `contracts/{__init__,errors,schemas}.py`
     - `db.py` (from `app/storage/db.py`)
     - `pricing.py` (already here from S1)
     - `routes.py` (from `app/api/routes.py`)
     - `runner.py` (from `app/orchestrator/runner.py`)
     - `worker.py` (Clipper runtime builder `create_job_runtime`, `_sweep_media_cleanup`, `reconcile_loop`, `run_worker` extracted from `app/worker.py`)
     - `tool.py` (`ClipperTool` updated to import `app.tools.clipper.routes` & `app.tools.clipper.runner`)
   - `app/main.py`: thin FastAPI assembly entrypoint wiring `app/platform/*`, `ToolRegistry`, and `ClipperTool`.
   - `app/worker.py`: thin standalone worker CLI entrypoint (`python -m app.worker` keeping exact CLI flags `--once`, `--poll-interval`, `--reconcile-interval`, `--cleanup-interval`) delegating to `app.tools.clipper.worker`.
   - Delete `app/api/`, `app/blocks/`, `app/compute/`, `app/contracts/`, `app/orchestrator/`, `app/storage/`.

2. **Relative `Path(__file__)` & Subprocess Module Invocation Updates**
   - `app/tools/clipper/blocks/reframer.py`: `default_model = Path(__file__).resolve().parents[3] / "models" / "face_detection_yunet_2023mar.onnx"` (was `parent.parent`).
   - `app/tools/clipper/blocks/renderer.py`: `Path(__file__).resolve().parents[3] / "assets" / "fonts"` (was `parents[1]`).
   - `app/tools/clipper/compute/adapter.py`:
     - `APP_ROOT_DIR = Path(__file__).resolve().parents[3]` (was `parent.parent`).
     - Update subprocess commands from `python3 -m app.compute.sandbox_worker` to `python3 -m app.tools.clipper.compute.sandbox_worker`.
   - `app/tools/clipper/runner.py`:
     - Update subprocess command from `python3 -m app.orchestrator.runner` to `python3 -m app.tools.clipper.runner`.
   - `app/tools/clipper/compute/e2b_template/manage_template.py`: update docstring examples to `python -m app.tools.clipper.compute.e2b_template.manage_template`.

3. **Expanded AST Boundary Guard (`tests/test_architecture_boundaries.py`)**
   - Extract a reusable AST inspection helper `find_forbidden_imports(root_dir, allowed_prefixes)` so tests can verify:
     1. Every `.py` under `app/platform/` imports only `app.platform` (`allowed_prefixes=("app.platform",)`).
     2. Every `.py` under `app/tools/<tool>/` imports only `app.platform` or `app.tools.<tool>` (`allowed_prefixes=("app.platform", f"app.tools.{tool}")`), forbidding cross-tool imports (`app.tools.<other>`) and entrypoints (`app.main`, `app.worker`).
     3. Positive negative-test using `tmp_path` confirming the AST checker flags a synthetic `app/tools/upscaler/bad.py` importing `app.tools.clipper` or `app.main`, and a synthetic `app/platform/bad.py` importing `app.tools.clipper`.
   - Expand `LEGACY_MODULES` to all 10 removed paths: `app.config`, `app.api`, `app.auth`, `app.billing`, `app.blocks`, `app.compute`, `app.contracts`, `app.llm`, `app.orchestrator`, `app.storage` (asserting files/dirs are gone and zero text references exist across `app/` and `tests/`).

## Risks / Trade-offs

- **Moving `Path(__file__)` two levels deeper**: `renderer.py`, `reframer.py`, and `compute/adapter.py` calculate `app/` root relative to `__file__`. Verified directly by `test_media_precision.py` (pinned fonts & Dockerfile path) and `test_compute_adapter.py` (`build_app_code_bundle` compact check).
- **Subprocess module strings**: `sandbox_worker` and `runner` module strings are verified by `test_compute_adapter.py`, `test_e2b_publication.py`, and `test_two_engine_exports.py`.
