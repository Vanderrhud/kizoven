## MODIFIED Requirements

### Requirement: Clean Cut Without Legacy Import Paths

All relocated platform and tool modules MUST exist only under `app/platform/` and `app/tools/<tool>/`. Every legacy top-level package (`app/api`, `app/auth`, `app/billing`, `app/blocks`, `app/compute`, `app/contracts`, `app/llm`, `app/orchestrator`, `app/storage`, and `app/config.py`) and compatibility re-export SHALL NOT remain, and no source or test file may reference the removed module paths.

#### Scenario: Old module paths are gone
- **WHEN** the repository is searched for imports or string patch targets using `app.config`, `app.api`, `app.auth`, `app.billing`, `app.blocks`, `app.compute`, `app.contracts`, `app.llm`, `app.orchestrator`, or `app.storage`
- **THEN** no references remain and the old files and directories do not exist

#### Scenario: Standard library module names are not shadowed
- **WHEN** the application is imported in a process
- **THEN** `import platform` still resolves to the Python standard library module

## ADDED Requirements

### Requirement: Tool Isolation From Other Tools and Entrypoints

No module under `app/tools/<tool>/` SHALL import any module from another tool (`app.tools.<other>`) or from top-level application entrypoints (`app.main`, `app.worker`), including relative imports resolving outside `app.tools.<tool>` or `app.platform`. An automated AST boundary test MUST parse every tool source file and fail with the offending file and import when violated.

#### Scenario: Clipper tool modules import only platform or clipper modules
- **WHEN** the boundary test parses every `.py` file under `app/tools/clipper/`
- **THEN** every `app.*` import resolves inside `app.platform` or `app.tools.clipper`, and the test passes

#### Scenario: Cross-tool or entrypoint import is detected
- **WHEN** a tool module imports another tool (`app.tools.<other>`) or a top-level entrypoint (`app.main` or `app.worker`)
- **THEN** the boundary test helper reports the offending file and import
