# Proposal: Clipper Tool Extraction and Full Boundary Enforcement (Split Stage S2)

## Why

Stage S1 (`2026-12-22-platform-core-and-tool-registry`) extracted `app/platform/*`, introduced `ToolRegistry`, and enforced platform isolation. However, Video Clipper code still occupies six legacy top-level directories under `kizoven-api/app/` (`api/`, `blocks/`, `compute/`, `contracts/`, `orchestrator/`, `storage/`), `media_grants.py` still sits under `app/api/`, and `app/worker.py` directly wires Clipper internals. Completing stage S2 finishes decision `D-014` by consolidating all Video Clipper code under `app/tools/clipper/`, moving shared media grants into `app/platform/storage/`, removing every legacy top-level package with no shims, and enforcing tool-to-tool isolation via automated AST tests.

## What Changes

- Move `app/api/media_grants.py` into `app/platform/storage/media_grants.py` (it depends only on `app.platform.storage.workspace` and provides shared `MediaCORSMiddleware` + HMAC range streaming grants).
- Move all Video Clipper modules into `app/tools/clipper/`:
  - `app/api/routes.py` -> `app/tools/clipper/routes.py`
  - `app/blocks/*` -> `app/tools/clipper/blocks/*`
  - `app/compute/*` -> `app/tools/clipper/compute/*`
  - `app/contracts/{schemas,errors}.py` -> `app/tools/clipper/contracts/{schemas,errors}.py`
  - `app/orchestrator/runner.py` -> `app/tools/clipper/runner.py`
  - `app/storage/db.py` -> `app/tools/clipper/db.py`
  - Extract Clipper worker/cleanup/reconcile runtime helpers from `app/worker.py` into `app/tools/clipper/worker.py`, keeping `app/worker.py` as the thin multi-tool CLI entrypoint (`python -m app.worker`) and `app/main.py` as the thin FastAPI assembly entrypoint.
- Fix all moved `Path(__file__)` asset/model/app-root anchors (`renderer.py`, `reframer.py`, `compute/adapter.py`) and subprocess module invocations (`python3 -m app.tools.clipper.compute.sandbox_worker`, `python3 -m app.tools.clipper.runner`).
- Delete all legacy top-level directories (`app/api/`, `app/blocks/`, `app/compute/`, `app/contracts/`, `app/orchestrator/`, `app/storage/`) with no compatibility shims, and update every import and string patch target across `kizoven-api/app/` and `kizoven-api/tests/`.
- Expand `tests/test_architecture_boundaries.py` to enforce full `D-014` boundaries:
  1. `app/platform/*` imports only `app.platform` (or external/stdlib).
  2. `app/tools/<tool>/*` imports only `app.platform` or `app.tools.<tool>` (never another tool, never `app.main` or `app.worker`), including a positive negative-test proving cross-tool imports are caught.
  3. Zero legacy top-level directories or references remain anywhere in `app/` or `tests/`.
- Preserve every HTTP URL, JSON contract, error code, PostgreSQL table, and CLI command (`uvicorn app.main:app`, `python -m app.worker`).

## Capabilities

### New Capabilities
<!-- None; extends existing platform-tool-boundary specification. -->

### Modified Capabilities
- `platform-tool-boundary`: Extend clean-cut removal to all legacy top-level packages and add automated tool-to-tool and entrypoint import isolation checks across `app/tools/*`.

## Impact

- Relocated files across `kizoven-api/app/platform/storage/` and `kizoven-api/app/tools/clipper/`.
- Removed legacy directories: `kizoven-api/app/{api,blocks,compute,contracts,orchestrator,storage}/`.
- Updated `kizoven-api/app/main.py`, `kizoven-api/app/worker.py`, and all test imports/patch targets under `kizoven-api/tests/`.
- Expanded `kizoven-api/tests/test_architecture_boundaries.py`.
- Updated `docs/living/ARCHITECTURE.md`, `README.md` (if referencing moved paths), and `docs/temporary/research/production-architecture-rethink.md`.
