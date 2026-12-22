# platform-tool-boundary Specification

## Purpose

Separate shared platform code from tool code in `kizoven-api`, enforce that separation with an automated boundary test, and let tools plug into the platform through a registry without the platform importing them.

## Requirements

### Requirement: Platform Isolation From Tools

No module under `app/platform/` SHALL import any `app.*` module outside `app.platform`, including relative imports that resolve outside it. An automated test MUST parse every platform source file and fail with the offending file and import when this rule is violated.

#### Scenario: Platform module imports only platform or third-party modules
- **WHEN** the boundary test parses every `.py` file under `app/platform/`
- **THEN** every `app.*` import resolves inside `app.platform`, and the test passes

#### Scenario: Forbidden import is detected
- **WHEN** a platform module imports `app.tools.clipper` or any legacy path such as `app.config`
- **THEN** the boundary test fails and names the file and the import

### Requirement: Clean Cut Without Legacy Import Paths

All relocated platform and tool modules MUST exist only under `app/platform/` and `app/tools/<tool>/`. Every legacy top-level package (`app/api`, `app/auth`, `app/billing`, `app/blocks`, `app/compute`, `app/contracts`, `app/llm`, `app/orchestrator`, `app/storage`, and `app/config.py`) and compatibility re-export SHALL NOT remain, and no source or test file may reference the removed module paths.

#### Scenario: Old module paths are gone
- **WHEN** the repository is searched for imports or string patch targets using `app.config`, `app.api`, `app.auth`, `app.billing`, `app.blocks`, `app.compute`, `app.contracts`, `app.llm`, `app.orchestrator`, or `app.storage`
- **THEN** no references remain and the old files and directories do not exist

#### Scenario: Standard library module names are not shadowed
- **WHEN** the application is imported in a process
- **THEN** `import platform` still resolves to the Python standard library module

### Requirement: Tool Registry Contract

The platform SHALL provide a `ToolRegistry` that registers tools by unique name and exposes their routers, merged credit rate catalogs, and user-data erasure hooks. Registering a duplicate tool name or a rate key claimed by two tools MUST raise an error at registration time.

#### Scenario: Registered tool supplies router and rates
- **WHEN** the Clipper tool is registered with the application
- **THEN** its routes are served unchanged and its rate catalog appears in the balance response

#### Scenario: Duplicate registration is rejected
- **WHEN** a second tool registers the same name or the same rate key
- **THEN** the registry raises an error and keeps the first registration

### Requirement: Atomic Account Erasure Through Registered Hooks

Account deletion SHALL run every registered tool erasure hook inside the same database transaction that locks and deletes the user, and SHALL fail the whole deletion if any hook raises. A hook reporting active work MUST cause an HTTP `409` with the existing `account_has_active_jobs` code and leave all data intact.

#### Scenario: Deletion erases tool data and user together
- **WHEN** an authenticated user with Clipper jobs deletes their account
- **THEN** their jobs, clips, and the user row are removed in one transaction and the media cleanup identifiers are returned for deferred cleanup

#### Scenario: Active work blocks deletion
- **WHEN** a registered hook reports that the user has active work
- **THEN** the API responds `409` with `account_has_active_jobs` and no user or tool data is deleted

### Requirement: Credit Balance Response Compatibility

`GET /api/billing/balance` MUST keep its existing response shape, with `rates` assembled from registered tools, so the Clipper rates (`analysis_per_minute` and `render_per_clip` for `720p` and `1080p`) are unchanged.

#### Scenario: Balance response is unchanged
- **WHEN** an authenticated user requests `GET /api/billing/balance`
- **THEN** the response contains `balance` and `rates.analysis_per_minute` and `rates.render_per_clip` with the same values as before the split

### Requirement: Tool Isolation From Other Tools and Entrypoints

No module under `app/tools/<tool>/` SHALL import any module from another tool (`app.tools.<other>`) or from top-level application entrypoints (`app.main`, `app.worker`), including relative imports resolving outside `app.tools.<tool>` or `app.platform`. An automated AST boundary test MUST parse every tool source file and fail with the offending file and import when violated.

#### Scenario: Clipper tool modules import only platform or clipper modules
- **WHEN** the boundary test parses every `.py` file under `app/tools/clipper/`
- **THEN** every `app.*` import resolves inside `app.platform` or `app.tools.clipper`, and the test passes

#### Scenario: Cross-tool or entrypoint import is detected
- **WHEN** a tool module imports another tool (`app.tools.<other>`) or a top-level entrypoint (`app.main` or `app.worker`)
- **THEN** the boundary test helper reports the offending file and import
