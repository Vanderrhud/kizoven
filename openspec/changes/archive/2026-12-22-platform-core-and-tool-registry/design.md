# Design: Platform Core and Tool Registry (S1)

## Context

See `proposal.md` and decision `D-014`. Verified coupling today: `auth/store.py:erase_account(jobs: JobRepository, ...)` calls `jobs.erase_owned_jobs(conn, ...)`; `auth/account_routes.py` reaches `runner.repo`, `runner.storage`, and `runner.is_job_live`; `billing/routes.py` imports `billing/pricing.py`, which imports Clipper `OutputResolution`; `auth/store.py` imports `_PostgresConnectionPool` from `storage/db.py`. `app/api/routes.py`, `media_grants.py`, `orchestrator/`, `blocks/`, `compute/`, `storage/db.py`, `contracts/schemas.py`, `contracts/errors.py`, `worker.py` stay in place until S2.

## Goals / Non-Goals

**Goals:**
- Move shared modules into `app/platform/` and make the boundary machine-enforced.
- Invert the two platform-to-Clipper dependencies through `ToolRegistry`.
- Keep URLs, JSON shapes, error codes, and tables identical.

**Non-Goals:**
- Moving Clipper blocks, runner, routes, repository, or compute (S2).
- Splitting `Settings`, generalizing compute, or generalizing `JobRepository` (`D-014`).
- Any frontend change.

## Decisions

1. **Target layout**
   - `app/platform/config.py` (from `app/config.py`).
   - `app/platform/identity/{dependencies,store,routes,account_routes,google,passwords}.py` (from `app/auth/`).
   - `app/platform/billing/{errors,grant,store,routes}.py` (from `app/billing/`, excluding pricing).
   - `app/platform/storage/{adapter,workspace}.py` (from `app/storage/adapter.py` and `app/contracts/workspace.py`).
   - `app/platform/llm/adapter.py` (from `app/llm/`).
   - `app/platform/work/{postgres,notifications,pagination,registry}.py`.
   - `app/tools/__init__.py`, `app/tools/clipper/__init__.py`, `app/tools/clipper/pricing.py`.
   - Every new package has an `__init__.py`. Old files and empty old packages are deleted.

2. **`work/postgres.py` and `work/notifications.py`**: move `_PostgresConnectionPool` (renamed `PostgresConnectionPool`) and `PostgresNotificationHub` out of `storage/db.py` unchanged in behavior. Channel names `JOB_EVENTS_CHANNEL` and `JOB_QUEUE_CHANNEL` stay in `storage/db.py` because they are Clipper job channels; the hub takes channel names as arguments today and must keep doing so.

3. **`work/pagination.py`**: provide `CursorCodec(kinds: Mapping[str, tuple[str, ...]])` with `encode(kind, **fields)`, `decode(token, expected_kind, scope=None)`, and `InvalidCursorError(ValueError)`, reproducing the current validation (version `1`, canonical urlsafe base64 without padding, non-empty NUL-free strings, kind check, `job_id` scope check). `storage/db.py` keeps `encode_pagination_cursor`, `decode_pagination_cursor`, and `InvalidPaginationCursorError` as thin wrappers over a `CursorCodec` configured with the three Clipper kinds, so existing callers and tests keep their names and behavior. `InvalidPaginationCursorError` subclasses `InvalidCursorError`.

4. **`work/registry.py`**
   - `UserDataLockedError(RuntimeError)`: raised by an eraser when the user has active work. `JobActiveError` in `storage/db.py` becomes a subclass.
   - `Tool` protocol: `name: str`; `routers() -> Sequence[APIRouter]`; `rates(settings) -> Mapping[str, Any]`; `erase_user_data(conn, user_id) -> Sequence[str]` returning identifiers for deferred media cleanup; optional `startup()` and `shutdown()` hooks (not required in S1; defined so S2 can use them).
   - `ToolRegistry`: `register(tool)` (duplicate name or duplicate top-level rate key raises `ValueError`), `routers()`, `rates(settings)` (merged), `erase_user_data(conn, user_id) -> list[str]` (calls hooks in registration order; any exception propagates so the caller's transaction rolls back).

5. **Account erasure**: `AuthRepository.erase_account(user_id, session_id, *, erase_tool_data: Callable[[Connection, str], Sequence[str]])`. Inside the existing transaction it locks the user, calls `erase_tool_data(conn, user_id)`, deletes the user row, and returns the identifiers. `account_routes.py` passes `request.app.state.tools.erase_user_data` and catches `UserDataLockedError` for the `409 account_has_active_jobs` response. The Clipper tool's hook is a closure created where the runner exists (`main.py` / runtime builder) that calls `repo.erase_owned_jobs(conn, user_id, is_live=runner.is_job_live, cleanup_location=..., r2=...)`. `request.app.state.attempt_media_cleanup` remains the post-commit cleanup callable.

6. **Balance rates**: `platform/billing/routes.py` returns `{"balance": ..., "rates": request.app.state.tools.rates(cfg)}`. The Clipper tool returns `{"analysis_per_minute": ..., "render_per_clip": {"720p": ..., "1080p": ...}}` using `tools/clipper/pricing.py`.

7. **Wiring**: introduce a small module `app/tools/clipper/tool.py` defining `ClipperTool` (router = `app.api.routes.router` for S1, rates, erasure hook). `main.py` builds `ToolRegistry`, registers `ClipperTool`, stores it at `app.state.tools`, and includes platform routers plus `registry.routers()`. `worker.py` imports updated paths only.

8. **Boundary guard test** (`tests/test_architecture_boundaries.py`): walk `app/platform/**/*.py` with `ast`; for each `Import` and `ImportFrom` (resolving relative levels against the module's package) assert that any module starting with `app.` equals or starts with `app.platform`. Also assert the legacy files and directories listed in the spec do not exist, grep `app/` and `tests/` text (including string literals) for removed module paths, and assert the standard-library `platform` module is not shadowed.

9. **Imports and tests**: update every import and every string target (for example `monkeypatch.setattr("app.config...")`, `patch("app.storage.adapter...")`) across `app/` and `tests/`. The E2B code bundle includes the whole `app/` tree, so `app/platform/` ships to the sandbox automatically; the bundle size test must still pass.

## Risks / Trade-offs

- **Stale string patch targets** fail only at runtime. The guard test greps for removed paths and the full suite must pass.
- **Directory name `platform`** can shadow the standard library only if `app/` itself is placed on `sys.path`. The service runs `app.main:app` and `python -m app.worker`, so it is not, and the guard test asserts it.
- **Registry shaped by one consumer**: the `Tool` contract is minimal and will be refined when a second tool exists.
- **Transitional layout**: until S2, Clipper code lives beside `app/platform/`; only the platform side of the boundary is enforced in S1.
