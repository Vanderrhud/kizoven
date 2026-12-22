"""Enforce the platform's import boundary and removal of legacy modules."""

import ast
import platform
import re
import sysconfig
from importlib.machinery import PathFinder
from importlib.util import resolve_name
from pathlib import Path


API_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = API_ROOT / "app"
LEGACY_MODULES = (
    ("app", "config"),
    ("app", "auth"),
    ("app", "billing"),
    ("app", "storage", "adapter"),
    ("app", "llm"),
    ("app", "contracts", "workspace"),
)


def test_platform_imports_stay_within_platform():
    violations = []
    for path in sorted((APP_ROOT / "platform").rglob("*.py")):
        package = ".".join(path.parent.relative_to(API_ROOT).parts)
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source, filename=str(path))):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                module = resolve_name("." * node.level + (node.module or ""), package)
                modules = [f"app.{alias.name}" for alias in node.names] if module == "app" else [module]
            else:
                continue
            for module in modules:
                if module.startswith("app.") and not (
                    module == "app.platform" or module.startswith("app.platform.")
                ):
                    violations.append(f"{path.relative_to(API_ROOT)}:{node.lineno}: {ast.unparse(node)}")
    assert not violations, "\n".join(violations)


def test_legacy_module_locations_are_gone():
    for parts in LEGACY_MODULES:
        path = API_ROOT.joinpath(*parts)
        assert not path.exists(), path
        assert not path.with_suffix(".py").exists(), path.with_suffix(".py")


def test_sources_do_not_reference_legacy_modules():
    removed_paths = [
        re.escape(separator.join(parts))
        for parts in LEGACY_MODULES
        for separator in (".", "/")
    ]
    legacy = re.compile(r"(?<![\w.])(?:" + "|".join(removed_paths) + r")(?![\w])")
    violations = []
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
                    violations.append(f"{path.relative_to(API_ROOT)}:{number}: {match.group()}")
    assert not violations, "\n".join(violations)


def test_import_platform_resolves_to_the_standard_library():
    stdlib_platform = Path(sysconfig.get_path("stdlib")) / "platform.py"
    assert Path(platform.__file__).resolve() == stdlib_platform.resolve()
    spec = PathFinder.find_spec("platform")
    assert spec is not None and spec.origin is not None
    assert Path(spec.origin).resolve() == stdlib_platform.resolve()
