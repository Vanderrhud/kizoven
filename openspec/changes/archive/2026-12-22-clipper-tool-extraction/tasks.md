# Tasks: Clipper Tool Extraction and Full Boundary Enforcement (S2)

## 1. Relocate Media Grants and Clipper Modules (Clean Cut)

- [x] 1.1 Move `kizoven-api/app/api/media_grants.py` to `kizoven-api/app/platform/storage/media_grants.py` and update callers in `main.py`, `routes.py`, and tests; verify platform boundary check passes.
- [x] 1.2 Move `app/api/routes.py`, `app/blocks/*`, `app/compute/*`, `app/contracts/{schemas,errors}.py`, `app/orchestrator/runner.py`, and `app/storage/db.py` into `kizoven-api/app/tools/clipper/` (`routes.py`, `blocks/*`, `compute/*`, `contracts/*`, `runner.py`, `db.py`), extract Clipper runtime/cleanup/reconcile helpers into `kizoven-api/app/tools/clipper/worker.py`, keep `app/worker.py` as thin CLI entrypoint and `app/main.py` as thin FastAPI entrypoint, and delete all legacy top-level directories (`app/{api,blocks,compute,contracts,orchestrator,storage}/`) with no shims; verify zero legacy directories remain.
- [x] 1.3 Fix relative `Path(__file__)` anchors (`reframer.py` YuNet model, `renderer.py` pinned fonts, `compute/adapter.py` `APP_ROOT_DIR`) and subprocess module invocation strings (`python3 -m app.tools.clipper.compute.sandbox_worker`, `python3 -m app.tools.clipper.runner`), and update every import and string patch target across `kizoven-api/app/` and `kizoven-api/tests/`; verify `py_compile`, `test_compute_adapter.py`, `test_e2b_publication.py`, and `test_media_precision.py` pass.

## 2. Expanded AST Boundary Guard & Documentation

- [x] 2.1 Expand `kizoven-api/tests/test_architecture_boundaries.py` to enforce full tool-to-tool and entrypoint isolation (`app/tools/<tool>/*` imports only `app.platform` or `app.tools.<tool>`), add negative tests proving cross-tool and entrypoint imports are caught, and expand `LEGACY_MODULES` to all 10 removed paths; verify `tests/test_architecture_boundaries.py` and `tests/test_tool_registry.py` pass.
- [x] 2.2 Update `docs/living/ARCHITECTURE.md`, `README.md` (if any module paths changed), and `docs/temporary/research/production-architecture-rethink.md` to reflect the completed `app/platform/*` and `app/tools/clipper/*` layout; verify all documented paths exist.

## 3. Verification

- [x] 3.1 Verify `app.main` startup, run the full `kizoven-api` pytest suite against `autoclipper_test`, and run `openspec validate --all --strict`, confirming zero failures.

## Workflow follow-up

- Archive the change via `openspec archive` after verification passes, commit locally on `feat/reconstruct-6block-core`, and refresh Kokpit Kizoven & `MEMORY.md`.
