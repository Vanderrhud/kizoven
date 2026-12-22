# Tasks: Platform Core and Tool Registry (S1)

## 1. Work Primitives, Registry, and Boundary Guard

- [x] 1.1 Create `kizoven-api/app/platform/work/` with `postgres.py` (`PostgresConnectionPool`), `notifications.py` (`PostgresNotificationHub`), `pagination.py` (`CursorCodec`, `InvalidCursorError`), and `registry.py` (`Tool`, `ToolRegistry`, `UserDataLockedError`); make `storage/db.py` import them, keep `encode_pagination_cursor`, `decode_pagination_cursor`, and `InvalidPaginationCursorError` as thin wrappers, and make `JobActiveError` subclass `UserDataLockedError`; verify `tests/test_pagination.py` and `tests/test_worker_sse.py` still pass unchanged in behavior.
- [x] 1.2 Add `kizoven-api/tests/test_architecture_boundaries.py` (AST isolation check, removed-path grep, stdlib `platform` not shadowed) and `kizoven-api/tests/test_tool_registry.py` (registration, duplicate name and rate key rejection, merged rates, erasure ordering and exception propagation); verify both pass.

## 2. Relocate Platform Modules (Clean Cut)

- [x] 2.1 Move `config.py`, `auth/*`, `billing/{errors,grant,store,routes}.py`, `storage/adapter.py`, `contracts/workspace.py`, and `llm/*` into `kizoven-api/app/platform/{config,identity,billing,storage,llm}` per the design layout, delete the old files and empty packages, and update every import and every string patch target in `kizoven-api/app/` and `kizoven-api/tests/`; verify a repository search finds no removed module path and the application imports cleanly.
- [x] 2.2 Move `billing/pricing.py` to `kizoven-api/app/tools/clipper/pricing.py` (with `__init__.py` files for `app/tools` and `app/tools/clipper`) and update its callers; verify billing tests pass.

## 3. Registry Wiring and Inversions

- [x] 3.1 Add `kizoven-api/app/tools/clipper/tool.py` (`ClipperTool`: router, rates, erasure hook), build and register the registry in `main.py`, expose it as `app.state.tools`, change `AuthRepository.erase_account` and `account_routes.py` to use registered erasure hooks with `UserDataLockedError` mapped to `409 account_has_active_jobs`, and change the balance route to read `rates` from the registry; verify account deletion, active-job conflict, and balance tests pass with unchanged responses.
- [x] 3.2 Update `docs/living/ARCHITECTURE.md` (platform and tool layout, registry, boundary test) and any module paths in `README.md`; verify the documented paths exist.

## 4. Verification

- [x] 4.1 Run the new tests, affected suites, the full `kizoven-api` pytest suite against `autoclipper_test`, and `openspec validate --all --strict`, confirming zero failures.

## Workflow follow-up

- Archive the change via `openspec archive` after verification passes and commit locally on `feat/reconstruct-6block-core`.
