# Proposal: Platform Core and Tool Registry (Split Stage S1)

## Why

Decision `D-014` separates shared platform code from tool code so a second tool can be added without a rewrite. Today `kizoven-api/app/` mixes both: account erasure in `auth/store.py` calls the Clipper `JobRepository`, credit rates in `billing/pricing.py` import Clipper schemas, and the Postgres connection pool, notification hub, and cursor codec live inside the Clipper-specific `storage/db.py`. Nothing enforces a boundary, so coupling grows silently.

## What Changes

- Create `app/platform/` with `config`, `identity` (auth, sessions, Google OAuth, account deletion), `billing` (credit ledger, grants, errors, balance and ledger routes), `storage` (storage adapters and job workspace), `llm`, and `work` (Postgres connection pool, notification hub, generic cursor codec, and `ToolRegistry`).
- Add `ToolRegistry` and a `Tool` contract through which a tool supplies routers, credit rate catalogs, and user-data erasure hooks.
- Invert two platform-to-Clipper dependencies: account erasure runs registered erasure hooks inside the same transaction, and `GET /api/billing/balance` reads rates from registered tools.
- Move `billing/pricing.py` to `app/tools/clipper/pricing.py`. All other Clipper code stays in its current location until stage S2.
- Delete the old locations (`app/config.py`, `app/auth/`, `app/billing/` except moved pricing, `app/storage/adapter.py`, `app/llm/`, `contracts/workspace.py`) with no compatibility shims, and update every import in `app/` and `tests/`.
- Add an AST boundary guard test: no module under `app/platform/` may import any `app.*` module outside `app.platform`.
- Preserve every URL, JSON response shape, error code, and PostgreSQL table.

## Capabilities

### New Capabilities
- `platform-tool-boundary`: Enforced separation between `app/platform/*` and tool code, with a `ToolRegistry` contract for routers, rate catalogs, and atomic user-data erasure.

### Modified Capabilities
<!-- No externally visible behavior changes; existing account-management and credit-billing requirements remain satisfied. -->

## Impact

- New package: `kizoven-api/app/platform/`; new `kizoven-api/app/tools/clipper/pricing.py`.
- Updated imports across `kizoven-api/app/` and `kizoven-api/tests/`, including string-based patch targets.
- `kizoven-api/app/main.py` and `kizoven-api/app/worker.py` build a `ToolRegistry` and register the Clipper tool.
- New test: `kizoven-api/tests/test_architecture_boundaries.py`.
- Docs: `docs/living/ARCHITECTURE.md`, `README.md` if it lists module paths.
