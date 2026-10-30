#!/usr/bin/env python3
"""Architecture fitness functions: fail the build when the seams rot.

Static AST checks, no imports of the analysed code, so it runs fast and cannot be
fooled by import side effects. Each rule has a stable code (ARCH0xx) so the CI log
and the review comment can cite it.

Usage:
    python scripts/arch_check.py            # whole repo
    python scripts/arch_check.py --scope    # also: staged files are inside task scope
"""

from __future__ import annotations

import ast
import fnmatch
import itertools
import subprocess
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ROOT / "packages"

CORE = "ocrrag_core"
APP_MODULES = {"ocrrag_cli", "ocrrag_api"}
SERVICE_MODULES = {"ocrrag_services"}
# Libraries that are deliberately outside the app path: the app talks to ports, not to
# a particular engine or eval harness. The session journal is different: services own the
# chat use case, apps must not read the journal behind their back.
OUTSIDE_APPS = {"ocrrag_eval"}
SESSION_MODULE = "ocrrag_session_jsonl"
HEAVY_OR_UI = {
    "litestar",
    "fastapi",
    "starlette",
    "typer",
    "click",
    "rich",
    "textual",
    "torch",
    "numpy",
    "scipy",
    "sqlalchemy",
    "transformers",
    "docling",
    "httpx",
    "requests",
}
CORE_FORBIDDEN = HEAVY_OR_UI | {"os"}  # os.environ is config smuggling
MUTABLE_GLOBALS_OK = {
    "PORTS",
    "STAGE_KINDS",
    "RULES",
    "STAGE_ORDER",
    "INGEST_PORTS",
    "QUERY_PORTS",
    "__all__",
}
CONFORMANCE_REQUIRED = set()  # filled from PORTS at runtime via AST, see _check_conformance


@dataclass(frozen=True)
class Violation:
    path: Path
    line: int
    code: str
    message: str

    def __str__(self) -> str:
        rel = self.path.relative_to(ROOT)
        return f"{rel}:{self.line}: {self.code} {self.message}"


def _python_files(base: Path) -> Iterator[Path]:
    if not base.exists():
        return
    for path in sorted(base.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        yield path


def _source_files() -> Iterator[Path]:
    for package in sorted(PACKAGES.glob("*")):
        yield from _python_files(package / "src")
    yield from _python_files(ROOT / "services" / "src")
    for app in sorted((ROOT / "apps").glob("*")):
        yield from _python_files(app / "src")


def _layer(path: Path) -> str:
    try:
        return path.relative_to(PACKAGES).parts[0]
    except ValueError:
        pass
    parts = path.relative_to(ROOT).parts
    return parts[0] if parts and parts[0] in {"apps", "services"} else ""


def _imported_names(tree: ast.AST) -> Iterator[tuple[str, int]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                continue  # relative import stays inside the package
            if node.module:
                yield node.module, node.lineno


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _annotation_text(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover - defensive
        return type(node).__name__


def _is_core(path: Path) -> bool:
    return _layer(path) == "core"


def _own_plugin(path: Path) -> str | None:
    layer = _layer(path)
    if not layer.startswith("plugin-"):
        return None
    return layer.removeprefix("plugin-").replace("-", "_")


def _check_imports(path: Path, tree: ast.AST) -> list[Violation]:
    out: list[Violation] = []
    own = _own_plugin(path)
    for name, line in _imported_names(tree):
        top = name.split(".")[0]
        if _is_core(path) and top.startswith("ocrrag_plugin"):
            out.append(Violation(path, line, "ARCH001", f"core imports plugin '{name}'"))
        if _is_core(path) and top in CORE_FORBIDDEN:
            if top == "os" and not _imports_os_usage(tree):
                continue
            out.append(
                Violation(path, line, "ARCH002", f"core imports '{top}' — belongs in a plugin")
            )
        if own and top.startswith("ocrrag_plugin") and top != f"ocrrag_plugin_{own}":
            out.append(Violation(path, line, "ARCH003", f"plugin '{own}' imports plugin '{name}'"))
    return out


def _check_layers(path: Path, tree: ast.AST) -> list[Violation]:
    """ARCH017/018: dependencies point down; apps never import an engine or eval."""
    layer = _layer(path)
    if not layer:
        return []
    out: list[Violation] = []
    for name, line in _imported_names(tree):
        top = name.split(".")[0]
        if (
            layer in {"core", "services", "apps"}
            and top.startswith("ocrrag_plugin")
            and layer != "core"  # core -> plugin already reported as ARCH001
        ):
            out.append(
                Violation(
                    path,
                    line,
                    "ARCH018",
                    f"{layer} imports plugin '{name}' — apps reach ports, not engines",
                )
            )
        if layer in {"core", "services", "apps"} and top in OUTSIDE_APPS:
            out.append(
                Violation(
                    path,
                    line,
                    "ARCH018",
                    f"{layer} imports '{name}' — eval builds on core, not the reverse",
                )
            )
        if layer in {"core", "apps"} and top == SESSION_MODULE:
            out.append(
                Violation(
                    path,
                    line,
                    "ARCH018",
                    f"{layer} imports the session journal directly — the chat use case owns it",
                )
            )
        if layer == "core" and top in SERVICE_MODULES | APP_MODULES:
            out.append(
                Violation(path, line, "ARCH017", f"core imports '{name}' — upward dependency")
            )
        if layer == "services" and top in APP_MODULES:
            out.append(
                Violation(path, line, "ARCH017", f"services import '{name}' — upward dependency")
            )
        if layer.startswith("plugin-") and (
            top in SERVICE_MODULES | APP_MODULES | OUTSIDE_APPS or top == SESSION_MODULE
        ):
            out.append(
                Violation(
                    path,
                    line,
                    "ARCH017",
                    f"plugin imports '{name}' — only core and its own package are below it",
                )
            )
    return out


def _imports_os_usage(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "os"
            and node.attr in {"environ", "getenv", "putenv"}
        ):
            return True
    return False


def _check_prints(path: Path, tree: ast.AST) -> list[Violation]:
    return [
        Violation(
            path, node.lineno, "ARCH004", "print() in library code — use a logger or return data"
        )
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _call_name(node) == "print"
    ]


def _check_asserts(path: Path, tree: ast.AST) -> list[Violation]:
    if "conformance" in path.parts or "testing" in path.parts or "tests" in path.parts:
        return []
    return [
        Violation(
            path, node.lineno, "ARCH005", "assert outside tests/conformance — use explicit errors"
        )
        for node in ast.walk(tree)
        if isinstance(node, ast.Assert)
    ]


def _check_name_dispatch(path: Path, tree: ast.AST) -> list[Violation]:
    if not _is_core(path):
        return []
    out: list[Violation] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        sides = [node.left, *node.comparators]
        for left, right in itertools.pairwise(sides):
            pair = {left, right}
            has_const = any(isinstance(s, ast.Constant) and isinstance(s.value, str) for s in pair)
            has_name = any(
                isinstance(s, ast.Attribute) and s.attr in {"name", "plugin", "port"} for s in pair
            )
            if has_const and has_name:
                out.append(
                    Violation(
                        path,
                        node.lineno,
                        "ARCH006",
                        "core dispatches on a plugin name — move it into the plugin",
                    )
                )
    return out


def _check_part_usage(path: Path, tree: ast.AST) -> list[Violation]:
    if _is_core(path) or "tests" in path.parts or "labs" in path.parts:
        return []
    return [
        Violation(path, node.lineno, "ARCH007", "Pipeline.part() leaks plugins — use a use case")
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _call_name(node) == "part"
    ]


def _check_mutable_globals(path: Path, tree: ast.AST) -> list[Violation]:
    out: list[Violation] = []
    for node in tree.body if isinstance(tree, ast.Module) else []:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name) or target.id in MUTABLE_GLOBALS_OK:
            continue
        if (
            isinstance(node.value, ast.Call) and _call_name(node.value) in {"list", "dict", "set"}
        ) or isinstance(node.value, ast.Dict | ast.List | ast.Set):
            out.append(
                Violation(
                    path, node.lineno, "ARCH009", f"module-level mutable global '{target.id}'"
                )
            )
    return out


def _check_port_signatures(path: Path, tree: ast.AST) -> list[Violation]:
    if path.name != "ports.py" or not _is_core(path):
        return []
    out: list[Violation] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        args = [*node.args.args, *node.args.kwonlyargs]
        for arg in args:
            if arg.annotation is None:
                continue
            text = _annotation_text(arg.annotation)
            if "Any" in text and arg.arg not in {"settings", "deps"} and "Mapping[" not in text:
                out.append(
                    Violation(
                        path, node.lineno, "ARCH010", f"{node.name}({arg.arg}: Any) — type the port"
                    )
                )
    return out


def _check_asyncio(path: Path, tree: ast.AST) -> list[Violation]:
    if not _is_core(path):
        return []
    return [
        Violation(path, line, "ARCH014", "core uses asyncio directly — use anyio")
        for name, line in _imported_names(tree)
        if name.split(".")[0] in {"asyncio", "threading", "multiprocessing"}
    ]


def _port_names() -> set[str]:
    ports = ROOT / "packages/core/src/ocrrag_core/ports.py"
    tree = ast.parse(ports.read_text())
    names: set[str] = set()
    for node in tree.body:
        is_ports_assign = isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "PORTS" for t in node.targets
        )
        if is_ports_assign and isinstance(node.value, ast.Dict):
            names = {
                key.value
                for key in node.value.keys
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            }
    return names


def _check_conformance() -> list[Violation]:
    out: list[Violation] = []
    conf = ROOT / "packages/core/src/ocrrag_core/conformance"
    for port in sorted(_port_names()):
        module = conf / f"{port}.py"
        if not module.exists():
            out.append(Violation(module, 1, "ARCH011", f"no conformance suite for port '{port}'"))
            continue
        tree = ast.parse(module.read_text())
        exports = {
            node.name
            for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef)
            and node.name.startswith("check_")
        }
        if not exports:
            out.append(
                Violation(
                    module, 1, "ARCH011", f"conformance/{port}.py exports no check_* function"
                )
            )
    return out


def _check_plugin_entry_points() -> list[Violation]:
    out: list[Violation] = []
    for package in sorted(PACKAGES.glob("plugin-*")):
        pyproject = package / "pyproject.toml"
        if not pyproject.exists():
            out.append(Violation(package, 1, "ARCH012", "plugin package without pyproject.toml"))
            continue
        text = pyproject.read_text()
        if "ocrrag." not in text:
            out.append(
                Violation(pyproject, 1, "ARCH012", "plugin declares no 'ocrrag.<port>' entry point")
            )
    return out


def _check_error_handling(path: Path, tree: ast.AST) -> list[Violation]:
    """Bare `except:` and silent `except ...: pass` hide bugs."""
    out: list[Violation] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        if node.type is None:
            out.append(
                Violation(path, node.lineno, "ARCH016", "bare except: — catch a specific error")
            )
        body = [stmt for stmt in node.body if not isinstance(stmt, ast.Pass)]
        if not body and node.type is not None:
            out.append(
                Violation(
                    path, node.lineno, "ARCH016", "except ...: pass swallows the error silently"
                )
            )
    return out


def check_repo() -> list[Violation]:
    violations: list[Violation] = []
    for path in _source_files():
        tree = ast.parse(path.read_text(), filename=str(path))
        violations.extend(_check_imports(path, tree))
        violations.extend(_check_layers(path, tree))
        violations.extend(_check_prints(path, tree))
        violations.extend(_check_asserts(path, tree))
        violations.extend(_check_name_dispatch(path, tree))
        violations.extend(_check_part_usage(path, tree))
        violations.extend(_check_mutable_globals(path, tree))
        violations.extend(_check_port_signatures(path, tree))
        violations.extend(_check_asyncio(path, tree))
        violations.extend(_check_error_handling(path, tree))
    violations.extend(_check_conformance())
    violations.extend(_check_plugin_entry_points())
    return violations


# --- task scope ------------------------------------------------------------

ALWAYS_ALLOWED = (
    "docs/",
    "scripts/",
    "Makefile",
    "pyproject.toml",
    "uv.lock",
    ".pre-commit-config.yaml",
    "README.md",
    "AGENTS.md",
    ".gitignore",
)


def _task_scopes() -> list[str]:
    scopes: list[str] = []
    for path in sorted((ROOT / "docs/tasks").glob("*.md")):
        text = path.read_text()
        if "status: doing" not in text and "status: review" not in text:
            continue
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("- ") and ("/" in stripped or "*" in stripped):
                scopes.append(stripped.removeprefix("- ").strip())
    return scopes


def _staged_files() -> list[str]:
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return [line for line in result.stdout.splitlines() if line]


def _matches(path: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatch(path, pattern) or path.startswith(pattern) for pattern in patterns)


def check_scope() -> list[Violation]:
    staged = _staged_files()
    if not staged:
        return []
    scopes = _task_scopes()
    allowed = (*ALWAYS_ALLOWED, *scopes)
    out: list[Violation] = []
    for path in staged:
        if _matches(path, allowed):
            continue
        out.append(
            Violation(
                ROOT / path,
                1,
                "ARCH013",
                "staged file is outside every active task scope (docs/tasks/*.md)",
            )
        )
    return out


def main(argv: list[str]) -> int:
    violations = check_repo()
    if "--scope" in argv:
        violations.extend(check_scope())
    for violation in violations:
        print(violation)
    if violations:
        print(f"\n{len(violations)} architecture violation(s)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
