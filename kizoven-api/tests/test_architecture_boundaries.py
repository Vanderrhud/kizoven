"""Enforce platform and tool import boundaries and removal of legacy modules."""

import ast
import platform
import re
import sysconfig
from collections.abc import Iterator
from importlib.machinery import PathFinder
from importlib.util import resolve_name
from pathlib import Path


API_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = API_ROOT / "app"
LEGACY_MODULES = (
    "config", "api", "auth", "billing", "blocks",
    "compute", "contracts", "llm", "orchestrator", "storage",
)


def _application_imports(
    path: Path, source: str, api_root: Path
) -> Iterator[tuple[ast.Import | ast.ImportFrom, list[str]]]:
    package = ".".join(path.parent.relative_to(api_root).parts)
    for node in ast.walk(ast.parse(source, filename=str(path))):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            modules = [f"{module}.{alias.name}" for alias in node.names]
        else:
            continue
        local = [name for name in modules if name == "app" or name.startswith("app.")]
        if local:
            yield node, local


def find_forbidden_imports(
    root_dir: Path, api_root: Path, allowed_prefixes: tuple[str, ...]
) -> list[str]:
    allowed_submodules = tuple(f"{prefix}." for prefix in allowed_prefixes)
    violations = []
    for path in sorted(root_dir.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        for node, modules in _application_imports(path, source, api_root):
            if any(
                module not in allowed_prefixes and not module.startswith(allowed_submodules)
                for module in modules
            ):
                violations.append(f"{path.relative_to(api_root)}:{node.lineno}: {ast.unparse(node)}")
    return violations


def test_platform_imports_stay_within_platform():
    violations = find_forbidden_imports(APP_ROOT / "platform", API_ROOT, ("app.platform",))
    assert not violations, "\n".join(violations)


def test_tool_imports_stay_within_the_tool_and_platform():
    violations = []
    for tool in sorted((APP_ROOT / "tools").iterdir()):
        if tool.is_dir() and tool.name != "__pycache__":
            violations.extend(find_forbidden_imports(tool, API_ROOT, ("app.platform", f"app.tools.{tool.name}")))
    assert not violations, "\n".join(violations)


def test_find_forbidden_imports_detects_tool_and_entrypoint_imports(tmp_path):
    platform_dir = tmp_path / "app/platform"
    platform_dir.mkdir(parents=True)
    (platform_dir / "bad.py").write_text("import app.tools.clipper\n", encoding="utf-8")
    upscaler_dir = tmp_path / "app/tools/upscaler"
    upscaler_dir.mkdir(parents=True)
    (upscaler_dir / "bad.py").write_text(
        "from app.tools.clipper import db\n"
        "from ..clipper import db\n"
        "import app.main\n"
        "from app import worker\n"
        "from app.platform import config\n"
        "from . import routes\n",
        encoding="utf-8",
    )

    assert find_forbidden_imports(platform_dir, tmp_path, ("app.platform",)) == [
        "app/platform/bad.py:1: import app.tools.clipper",
    ]
    assert find_forbidden_imports(upscaler_dir, tmp_path, ("app.platform", "app.tools.upscaler")) == [
        "app/tools/upscaler/bad.py:1: from app.tools.clipper import db",
        "app/tools/upscaler/bad.py:2: from ..clipper import db",
        "app/tools/upscaler/bad.py:3: import app.main",
        "app/tools/upscaler/bad.py:4: from app import worker",
    ]


def test_legacy_module_locations_are_gone():
    for name in LEGACY_MODULES:
        path = APP_ROOT / name
        assert not path.exists(), path
        assert not path.with_suffix(".py").exists(), path.with_suffix(".py")


def test_sources_do_not_reference_legacy_modules():
    removed_paths = [
        re.escape(f"app{separator}{name}")
        for name in LEGACY_MODULES
        for separator in (".", "/")
    ]
    legacy = re.compile(r"(?<![\w.])(?:" + "|".join(removed_paths) + r")(?![\w])")
    violations = set()
    for root in (APP_ROOT, API_ROOT / "tests"):
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.name.startswith(".") or "__pycache__" in path.parts:
                continue
            try:
                source = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for number, line in enumerate(source.splitlines(), 1):
                if match := legacy.search(line):
                    violations.add((path.relative_to(API_ROOT), number, match.group()))
            if path.suffix == ".py":
                for node, modules in _application_imports(path, source, API_ROOT):
                    for module in modules:
                        if match := legacy.match(module):
                            violations.add((path.relative_to(API_ROOT), node.lineno, match.group()))
    assert not violations, "\n".join(f"{path}:{line}: {name}" for path, line, name in sorted(violations))


def test_import_platform_resolves_to_the_standard_library():
    stdlib_platform = Path(sysconfig.get_path("stdlib")) / "platform.py"
    assert Path(platform.__file__).resolve() == stdlib_platform.resolve()
    spec = PathFinder.find_spec("platform")
    assert spec is not None and spec.origin is not None
    assert Path(spec.origin).resolve() == stdlib_platform.resolve()
