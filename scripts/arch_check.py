#!/usr/bin/env python3
"""Architecture fitness functions: fail the build when the seams rot.

Static AST checks, no imports of the analysed code, so it runs fast and cannot be
fooled by import side effects. Each rule has a stable code (ARCH0xx) so the CI log and
the review comment can cite it. Codes are never renumbered or reused: a retired code
stays a gap in the table.

Rules come in two shapes:

- file rules (`analyze_source`) inspect one source file and are pure: same AST in,
  same violations out, no filesystem. `packages/core/tests/test_arch_rules.py` relies
  on that.
- repo rules (`analyze_repo`) need the whole tree: ports, stage kinds, package
  metadata, docs, task scopes.

Usage:
    python scripts/arch_check.py                       # whole repo
    python scripts/arch_check.py --list                # every rule, one line each
    python scripts/arch_check.py --select ARCH017      # only these rules
    python scripts/arch_check.py --ignore ARCH005      # all but these
    python scripts/arch_check.py --format github       # CI annotations
    python scripts/arch_check.py --format json         # machine-readable
    python scripts/arch_check.py --scope --base main   # staged/changed files in task scope
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import itertools
import json
import subprocess
import sys
import tomllib
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from importlib.metadata import packages_distributions
from pathlib import Path
from typing import Literal

ROOT = Path(__file__).resolve().parent.parent

CORE_MODULE = "ocrrag_core"
# What a plugin may import from the core. Everything else - the runtime (pipeline,
# registry, spec, rules, stage kinds, fusion, packing) and the seams - is off limits:
# a new core module is forbidden by default, so the allowlist only grows on purpose.
CORE_PLUGIN_API = ("ocrrag_core.ports", "ocrrag_core.types", "ocrrag_core.errors")
CORE_TEST_MODULES = ("ocrrag_core.testing", "ocrrag_core.conformance")

# Libraries the core may never import: UI, model runtimes, database drivers. A plugin
# owns the heavy dependency; the core stays importable in a bare interpreter.
HEAVY_OR_UI = frozenset(
    {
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
)

# The whole third-party surface of the core. An allowlist, not a blocklist: a new
# dependency is a decision that changes how importable `ocrrag_core` is.
CORE_IMPORT_ALLOWLIST = frozenset({"pydantic", "yaml", "anyio"})

OS_ENV_NAMES = frozenset({"environ", "getenv", "putenv"})

MUTABLE_GLOBALS_OK = frozenset(
    {
        "PORTS",
        "STAGE_KINDS",
        "CAPABILITY_PORTS",
        "RULES",
        "INGEST_PORTS",
        "QUERY_PORTS",
        "INDEX_PORTS",
        "__all__",
    }
)

Layer = Literal["core", "plugin", "lib", "eval", "session", "app", "service", "other"]

# Packages that are neither a plugin nor the core. The core must not know any of them.
NON_CORE_PREFIX = "ocrrag_"


@dataclass(frozen=True)
class Violation:
    path: Path
    line: int
    code: str
    message: str

    def as_text(self) -> str:
        return f"{self.rel}:{self.line}: {self.code} {self.message}"

    def as_github(self) -> str:
        return f"::error file={self.rel},line={self.line},title={self.code}::{self.message}"

    def as_json(self) -> dict[str, object]:
        return {
            "path": self.rel,
            "line": self.line,
            "code": self.code,
            "message": self.message,
        }

    @property
    def rel(self) -> str:
        try:
            return self.path.relative_to(ROOT).as_posix()
        except ValueError:
            return self.path.as_posix()


# --- sources ---------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    """One Python file, already parsed, with the layer facts the rules need."""

    path: Path
    tree: ast.Module
    layer: Layer
    module: str = ""  # importable top-level module, e.g. "ocrrag_plugin_ocr_unlimited"
    plugin_slug: str = ""  # "ocr-unlimited" for plugin-ocr-unlimited
    # Core submodule names, so `from ocrrag_core import testing` can be told apart from
    # `from ocrrag_core import estimate_tokens` without importing anything.
    core_modules: frozenset[str] = frozenset()

    @classmethod
    def parse(
        cls,
        path: Path,
        text: str | None = None,
        core_modules: frozenset[str] = frozenset(),
    ) -> Source:
        layer, module, slug = _classify(path)
        source = text if text is not None else path.read_text(encoding="utf-8")
        return cls(
            path=path,
            tree=ast.parse(source, filename=str(path)),
            layer=layer,
            module=module,
            plugin_slug=slug,
            core_modules=core_modules,
        )

    @property
    def is_core(self) -> bool:
        return self.layer == "core"

    @property
    def is_plugin(self) -> bool:
        return self.layer == "plugin"


def _classify(path: Path) -> tuple[Layer, str, str]:
    """Layer, importable module and plugin slug, from the path alone."""
    try:
        parts = path.relative_to(ROOT).parts
    except ValueError:
        return "other", "", ""
    if len(parts) > 3 and parts[0] == "services" and parts[1] == "src":
        return "service", parts[2], ""
    if len(parts) < 2 or parts[0] not in {"packages", "apps"}:
        return "other", "", ""
    package = parts[1]
    module = parts[3] if len(parts) > 3 and parts[2] == "src" else ""
    if parts[0] == "apps":
        return "app", module, ""
    if package == "core":
        return "core", module, ""
    if package == "eval":
        return "eval", module, ""
    if package.startswith("plugin-"):
        return "plugin", module, package.removeprefix("plugin-")
    if package.startswith("lib-"):
        return "lib", module, ""
    if package.startswith("session-"):
        return "session", module, ""
    return "other", module, ""


def _source_files(root: Path = ROOT) -> Iterator[Path]:
    for base in (root / "packages", root / "apps"):
        if not base.exists():
            continue
        for package in sorted(base.glob("*")):
            for path in sorted((package / "src").rglob("*.py")):
                if "__pycache__" not in path.parts:
                    yield path
    # `services/` is a single package at the repository root, not `services/<name>/src`.
    for path in sorted((root / "services" / "src").rglob("*.py")):
        if "__pycache__" not in path.parts:
            yield path


def _imports(tree: ast.Module) -> Iterator[tuple[str, int]]:
    """Every absolute module path a file imports."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom):
            if node.level or not node.module:
                continue  # relative import stays inside the package
            yield node.module, node.lineno


def _submodule_imports(tree: ast.Module, known: frozenset[str]) -> Iterator[tuple[str, int]]:
    """`from ocrrag_core import testing` -> `ocrrag_core.testing` when `testing` is a module.

    `from ocrrag_core import estimate_tokens` imports a name, not a submodule; only names
    that exist as modules in the imported package count.
    """
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.level or not node.module:
            continue
        for alias in node.names:
            if alias.name in known:
                yield f"{node.module}.{alias.name}", node.lineno


def _matches(module: str, prefixes: Iterable[str]) -> bool:
    """Prefix match on module paths and on name families (`ocrrag_plugin` -> `ocrrag_plugin_*`)."""
    return any(
        module == prefix or module.startswith(f"{prefix}.") or module.startswith(f"{prefix}_")
        for prefix in prefixes
    )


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
    except Exception:  # pragma: no cover - defensive, unparse handles valid AST
        return type(node).__name__


# --- rule registry ---------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    code: str
    title: str
    check: Callable[[Source], Iterable[Violation]]


@dataclass(frozen=True)
class RepoRule:
    code: str
    title: str
    check: Callable[[Repo], Iterable[Violation]]


def _ban(
    code: str,
    title: str,
    *,
    applies: Callable[[Source], bool],
    prefixes: Iterable[str],
    reason: str,
) -> Rule:
    """A rule that forbids an importer layer from importing a set of module prefixes."""

    def check(source: Source) -> list[Violation]:
        if not applies(source):
            return []
        return [
            Violation(source.path, line, code, f"{reason} ('{module}')")
            for module, line in _imports(source.tree)
            if _matches(module, prefixes)
        ]

    return Rule(code, title, check)


def _check_core_heavy(source: Source) -> list[Violation]:
    if not source.is_core:
        return []
    out: list[Violation] = []
    for module, line in _imports(source.tree):
        top = module.split(".")[0]
        if top in HEAVY_OR_UI:
            out.append(
                Violation(
                    source.path,
                    line,
                    "ARCH002",
                    f"core imports '{top}' - heavy/UI deps belong in a plugin",
                )
            )
        elif (
            top != "__future__"
            and not top.startswith("ocrrag_")
            and top not in CORE_IMPORT_ALLOWLIST
            and top not in sys.stdlib_module_names
        ):
            allowed = ", ".join(sorted(CORE_IMPORT_ALLOWLIST))
            out.append(
                Violation(
                    source.path,
                    line,
                    "ARCH002",
                    f"core imports '{top}' - core is limited to {allowed} and the stdlib",
                )
            )
    for node in ast.walk(source.tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "os"
            and node.attr in OS_ENV_NAMES
        ):
            out.append(
                Violation(
                    source.path,
                    node.lineno,
                    "ARCH002",
                    f"core reads os.{node.attr} - pass configuration in",
                )
            )
        elif (
            isinstance(node, ast.ImportFrom)
            and node.module == "os"
            and any(alias.name in OS_ENV_NAMES for alias in node.names)
        ):
            out.append(
                Violation(
                    source.path,
                    node.lineno,
                    "ARCH002",
                    "core imports the environment from os - pass configuration in",
                )
            )
    return out


def _check_plugin_sideways(source: Source) -> list[Violation]:
    if not source.is_plugin:
        return []
    own = f"ocrrag_plugin_{source.plugin_slug.replace('-', '_')}"
    return [
        Violation(
            source.path,
            line,
            "ARCH003",
            f"plugin '{source.plugin_slug}' imports plugin '{module}' - compose via ports",
        )
        for module, line in _imports(source.tree)
        if module.startswith("ocrrag_plugin") and not _matches(module, (own,))
    ]


def _check_prints(source: Source) -> list[Violation]:
    return [
        Violation(
            source.path,
            node.lineno,
            "ARCH004",
            "print() in library code - use a logger or return data",
        )
        for node in ast.walk(source.tree)
        if isinstance(node, ast.Call) and _call_name(node) == "print"
    ]


def _check_core_text(source: Source) -> list[Violation]:
    """The core returns codes, adapters own the words (ADR-0056)."""
    if not source.is_core:
        return []
    if {"conformance", "testing", "tests"} & set(source.path.parts):
        return []
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(source.tree)
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
        and isinstance(node.body[0].value.value, str)
    }
    return [
        Violation(
            source.path,
            node.lineno,
            "ARCH033",
            "non-ASCII user-facing text in core - return a code, render the words in an adapter",
        )
        for node in ast.walk(source.tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
        and len(node.value.strip()) > 2
        and any(ord(char) > 127 for char in node.value)
    ]


def _check_asserts(source: Source) -> list[Violation]:
    if {"conformance", "testing", "tests"} & set(source.path.parts):
        return []
    return [
        Violation(
            source.path,
            node.lineno,
            "ARCH005",
            "assert outside tests/conformance - use an explicit error",
        )
        for node in ast.walk(source.tree)
        if isinstance(node, ast.Assert)
    ]


def _check_name_dispatch(source: Source) -> list[Violation]:
    if not source.is_core:
        return []
    out: list[Violation] = []
    for node in ast.walk(source.tree):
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
                        source.path,
                        node.lineno,
                        "ARCH006",
                        "core dispatches on a plugin name - move it into the plugin",
                    )
                )
    return out


def _check_part_usage(source: Source) -> list[Violation]:
    if source.is_core or "tests" in source.path.parts or "labs" in source.path.parts:
        return []
    return [
        Violation(
            source.path,
            node.lineno,
            "ARCH007",
            "Pipeline.part() leaks plugins - use a use case",
        )
        for node in ast.walk(source.tree)
        if isinstance(node, ast.Call) and _call_name(node) == "part"
    ]


def _check_mutable_globals(source: Source) -> list[Violation]:
    out: list[Violation] = []
    for node in source.tree.body:
        annotation = None
        if isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
            annotation = _annotation_text(node.annotation)
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        else:
            continue
        if not isinstance(target, ast.Name) or target.id in MUTABLE_GLOBALS_OK or value is None:
            continue
        if annotation is not None and "Final" in annotation:
            continue  # `Final` is the declaration that this is a constant
        if (
            isinstance(value, ast.Call) and _call_name(value) in {"list", "dict", "set"}
        ) or isinstance(
            value,
            ast.Dict
            | ast.List
            | ast.Set
            | ast.DictComp
            | ast.ListComp
            | ast.SetComp
            | ast.GeneratorExp,
        ):
            out.append(
                Violation(
                    source.path,
                    node.lineno,
                    "ARCH009",
                    f"module-level mutable global '{target.id}' - "
                    "annotate it Final if it is a constant",
                )
            )
    return out


def _check_port_signatures(source: Source) -> list[Violation]:
    if source.path.name != "ports.py" or not source.is_core:
        return []
    out: list[Violation] = []
    for node in ast.walk(source.tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if node.returns is not None and "Any" in _annotation_text(node.returns):
            out.append(
                Violation(
                    source.path,
                    node.lineno,
                    "ARCH010",
                    f"{node.name}() returns Any - type the port",
                )
            )
        args = [*node.args.args, *node.args.kwonlyargs]
        for arg in args:
            if arg.annotation is None:
                continue
            text = _annotation_text(arg.annotation)
            if "Any" in text:
                out.append(
                    Violation(
                        source.path,
                        node.lineno,
                        "ARCH010",
                        f"{node.name}({arg.arg}: Any) - type the port",
                    )
                )
    return out


def _check_asyncio(source: Source) -> list[Violation]:
    if not source.is_core:
        return []
    return [
        Violation(source.path, line, "ARCH014", "core uses asyncio directly - use anyio")
        for module, line in _imports(source.tree)
        if module.split(".")[0] in {"asyncio", "threading", "multiprocessing"}
    ]


def _check_error_handling(source: Source) -> list[Violation]:
    """Bare `except:` and silent `except ...: pass` hide bugs."""
    out: list[Violation] = []
    for node in ast.walk(source.tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        if node.type is None:
            out.append(
                Violation(
                    source.path, node.lineno, "ARCH016", "bare except: - catch a specific error"
                )
            )
        body = [stmt for stmt in node.body if not isinstance(stmt, ast.Pass)]
        if not body and node.type is not None:
            out.append(
                Violation(
                    source.path,
                    node.lineno,
                    "ARCH016",
                    "except ...: pass swallows the error silently",
                )
            )
    return out


def _foreign_package_imports(source: Source, allowed: Iterable[str]) -> list[tuple[str, int]]:
    """Imports of other ocrrag packages outside the allowlist, submodules included."""
    own = source.module.split(".")[0]
    return [
        (module, line)
        for module, line in _imports(source.tree)
        if module.startswith(NON_CORE_PREFIX)
        and module.split(".")[0] != own
        and not _matches(module, (*allowed, own))
    ]


def _check_eval_dependencies(source: Source) -> list[Violation]:
    """ARCH018: eval reads recorded artifacts and metrics, never a plugin or a session log."""
    if source.layer != "eval":
        return []
    return [
        Violation(
            source.path,
            line,
            "ARCH018",
            "eval may import only the core, libs and itself - "
            f"a plugin belongs behind a recorded artifact ('{module}')",
        )
        for module, line in _foreign_package_imports(source, ("ocrrag_core", "ocrrag_lib"))
    ]


def _check_lib_dependencies(source: Source) -> list[Violation]:
    """ARCH022: a lib is shared code, so it may lean on the core and other libs only."""
    if source.layer != "lib":
        return []
    return [
        Violation(
            source.path,
            line,
            "ARCH022",
            "lib may import only the core, other libs and itself - "
            f"libs are shared, not composed ('{module}')",
        )
        for module, line in _foreign_package_imports(source, ("ocrrag_core", "ocrrag_lib"))
    ]


def _check_plugin_core_api(source: Source) -> list[Violation]:
    """ARCH017: a plugin sees the contract, never the machinery behind it."""
    if not source.is_plugin:
        return []
    out: list[Violation] = []
    for module, line in (
        *_imports(source.tree),
        *_submodule_imports(source.tree, source.core_modules),
    ):
        if not module.startswith(f"{CORE_MODULE}."):
            continue
        if _matches(module, CORE_PLUGIN_API) or _matches(module, CORE_TEST_MODULES):
            continue
        out.append(
            Violation(
                source.path,
                line,
                "ARCH017",
                "plugin imports core internals - the plugin API is the package root, "
                f"ports, types and errors ('{module}')",
            )
        )
    return out


def _check_plugin_test_doubles(source: Source) -> list[Violation]:
    """ARCH021: doubles live in tests, so a plugin cannot lean on them at runtime."""
    if not source.is_plugin:
        return []
    return [
        Violation(
            source.path,
            line,
            "ARCH021",
            f"plugin imports a core test double - conformance runs from tests ('{module}')",
        )
        for module, line in (
            *_imports(source.tree),
            *_submodule_imports(source.tree, source.core_modules),
        )
        if _matches(module, CORE_TEST_MODULES)
    ]


def _check_app_dependencies(source: Source) -> list[Violation]:
    """ARCH030: an app is a thin adapter; another app or a plugin is never its dependency."""
    if source.layer != "app":
        return []
    return [
        Violation(
            source.path,
            line,
            "ARCH030",
            "an app may import only the core, services, libs and itself - "
            f"'{module}' belongs to another layer",
        )
        for module, line in _foreign_package_imports(
            source, ("ocrrag_core", "ocrrag_services", "ocrrag_lib")
        )
    ]


def _check_service_dependencies(source: Source) -> list[Violation]:
    """ARCH031: the use-case layer is the composition root; it never imports an adapter."""
    if source.layer != "service":
        return []
    return [
        Violation(
            source.path,
            line,
            "ARCH031",
            "services may import only the core, libs, sessions and itself - "
            f"'{module}' belongs above or beside the use cases",
        )
        for module, line in _foreign_package_imports(
            source, ("ocrrag_core", "ocrrag_lib", "ocrrag_session")
        )
    ]


def _check_use_case_facade_imports(source: Source) -> list[Violation]:
    """ARCH036: use-case modules depend on policy, not on the facade that calls them.

    A runtime `from ..service import ...` makes the facade and its helpers import each
    other, so import order becomes load-bearing and is usually patched with `noqa: E402`.
    Types belong under `TYPE_CHECKING`; shared values belong in `policy.py`.
    """
    if source.layer != "service" or "use_cases" not in source.path.parts:
        return []
    type_checking: set[int] = set()
    for node in ast.walk(source.tree):
        if (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "TYPE_CHECKING"
        ):
            type_checking.update(
                line
                for body in node.body
                for child in ast.walk(body)
                if (line := getattr(child, "lineno", None)) is not None
            )
    return [
        Violation(
            source.path,
            node.lineno,
            "ARCH036",
            "use case imports the service facade at runtime - import policy or use TYPE_CHECKING",
        )
        for node in ast.walk(source.tree)
        if isinstance(node, ast.ImportFrom)
        and node.level > 0
        and node.module == "service"
        and node.lineno not in type_checking
    ]


def _check_app_service_facades(source: Source) -> list[Violation]:
    """ARCH037: an app imports the facade of a services subsystem, never its insides.

    `ocrrag_services.jobs` and `ocrrag_services.keys` are the public names of those
    subsystems; their submodules (`jobs.store`, `keys.pg_schema`, ...) are free to move.
    An app that reaches across the facade re-couples itself to the layout the facade
    exists to hide. Names imported *from* a facade (`from ocrrag_services.jobs import Job`)
    are fine; the rule is about importing subpackages, not about private symbol names.
    """
    if source.layer != "app":
        return []
    out: list[Violation] = []
    for module, line in _imports(source.tree):
        for facade in ("ocrrag_services.jobs", "ocrrag_services.keys"):
            if module.startswith(f"{facade}."):
                out.append(
                    Violation(
                        source.path,
                        line,
                        "ARCH037",
                        f"an app imports inside '{facade}' - the facade package is public, "
                        f"its submodules are not ('{module}')",
                    )
                )
    return out


def _check_core_upper_layers(source: Source) -> list[Violation]:
    """ARCH001 owns plugin imports; this rule owns everything else above the core."""
    if not source.is_core:
        return []
    return [
        Violation(
            source.path,
            line,
            "ARCH024",
            f"core imports an upper layer - the arrow points inward ('{module}')",
        )
        for module, line in _imports(source.tree)
        if module.startswith(NON_CORE_PREFIX)
        and not _matches(module, (CORE_MODULE,))
        and not module.startswith("ocrrag_plugin")
    ]


def _unique(violations: Iterable[Violation]) -> list[Violation]:
    """One violation per (file, line, rule): a line that breaks a rule once breaks it once."""
    seen: dict[tuple[Path, int, str], Violation] = {}
    for violation in violations:
        seen.setdefault((violation.path, violation.line, violation.code), violation)
    return list(seen.values())


def analyze_source(source: Source) -> list[Violation]:
    """Every file rule against one parsed file. Pure: no filesystem, no globals mutated."""
    return _unique(violation for rule in RULES for violation in rule.check(source))


RULES: tuple[Rule, ...] = (
    _ban(
        "ARCH001",
        "core must not import a plugin",
        applies=lambda source: source.is_core,
        prefixes=("ocrrag_plugin",),
        reason="core imports a plugin - depend on the port, not the implementation",
    ),
    Rule(
        "ARCH002",
        "core imports only its allowlist and the stdlib, and never the environment",
        _check_core_heavy,
    ),
    Rule("ARCH003", "a plugin must not import another plugin", _check_plugin_sideways),
    Rule("ARCH004", "no print() in library code", _check_prints),
    Rule("ARCH005", "no assert outside tests/conformance", _check_asserts),
    Rule("ARCH006", "core must not dispatch on a plugin name", _check_name_dispatch),
    Rule("ARCH007", "no Pipeline.part() outside tests/labs", _check_part_usage),
    Rule(
        "ARCH009",
        "no module-level mutable globals, including comprehensions",
        _check_mutable_globals,
    ),
    Rule("ARCH010", "port signatures must be typed, not Any", _check_port_signatures),
    Rule("ARCH033", "core carries no user-facing text", _check_core_text),
    Rule("ARCH014", "core uses anyio, not asyncio/threading", _check_asyncio),
    Rule("ARCH016", "no bare except / except: pass", _check_error_handling),
    Rule(
        "ARCH017",
        "a plugin may import only the core contract (ports, types, errors)",
        _check_plugin_core_api,
    ),
    Rule("ARCH018", "eval may import only the core, libs and itself", _check_eval_dependencies),
    Rule(
        "ARCH021",
        "plugin code must not import core testing/conformance doubles",
        _check_plugin_test_doubles,
    ),
    Rule(
        "ARCH022", "a lib may import only the core, other libs and itself", _check_lib_dependencies
    ),
    Rule("ARCH024", "core must not import eval, libs, sessions or apps", _check_core_upper_layers),
    Rule(
        "ARCH030",
        "an app may import only the core, services, libs and itself",
        _check_app_dependencies,
    ),
    Rule(
        "ARCH031",
        "services may import only the core, libs, sessions and itself",
        _check_service_dependencies,
    ),
    Rule(
        "ARCH036",
        "use cases import the service facade only under TYPE_CHECKING",
        _check_use_case_facade_imports,
    ),
    Rule(
        "ARCH037",
        "an app imports services facades, not subsystem internals",
        _check_app_service_facades,
    ),
)


# --- repo context ----------------------------------------------------------


@dataclass(frozen=True)
class Package:
    path: Path
    dir_name: str
    project_name: str
    modules: tuple[str, ...]
    entry_points: Mapping[str, Mapping[str, str]]
    dependencies: tuple[str, ...]
    # `[project.optional-dependencies]`: an import behind an `ImportError` guard is a real
    # dependency, it just lives in an extra so the base wheel stays light. Paddle is ~1 GB.
    extras: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> Package:
        data = tomllib.loads((path / "pyproject.toml").read_text(encoding="utf-8"))
        project = data.get("project", {})
        wheel = data.get("tool", {}).get("hatch", {}).get("build", {}).get("targets", {})
        modules = tuple(Path(entry).name for entry in wheel.get("wheel", {}).get("packages", []))
        return cls(
            path=path,
            dir_name=path.name,
            project_name=project.get("name", ""),
            modules=modules,
            entry_points=project.get("entry-points", {}),
            dependencies=tuple(project.get("dependencies", [])),
            extras={
                extra: tuple(requirements)
                for extra, requirements in project.get("optional-dependencies", {}).items()
            },
        )

    @property
    def declared(self) -> frozenset[str]:
        """Every distribution this package promises to install, required or optional."""
        requirements = list(self.dependencies)
        for extra in self.extras.values():
            requirements.extend(extra)
        return frozenset(_normalize_dist(_requirement_name(dep)) for dep in requirements)

    @property
    def ports(self) -> tuple[str, ...]:
        return tuple(
            group.removeprefix("ocrrag.")
            for group in self.entry_points
            if group.startswith("ocrrag.")
        )


@dataclass(frozen=True)
class Repo:
    root: Path
    packages: tuple[Package, ...] = ()
    ports: frozenset[str] = frozenset()
    stage_kinds: frozenset[str] = frozenset()
    capability_ports: frozenset[str] = frozenset()
    options_fields: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    core_modules: frozenset[str] = frozenset()
    plugin_deps_fields: frozenset[str] = frozenset()
    stage_injects: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @classmethod
    def load(cls, root: Path) -> Repo:
        packages = tuple(
            Package.load(path)
            for path in sorted((root / "packages").glob("*"))
            if (path / "pyproject.toml").exists()
        )
        return cls(
            root=root,
            packages=packages,
            ports=frozenset(_port_names(root)),
            stage_kinds=frozenset(_dict_keys(root, "stage_kinds.py", "STAGE_KINDS")),
            capability_ports=frozenset(_assigned_names(root, "stage_kinds.py", "CAPABILITY_PORTS")),
            options_fields=_options_fields(root),
            core_modules=frozenset(_core_module_names(root)),
            plugin_deps_fields=frozenset(_class_fields(root, "ports.py", "PluginDeps")),
            stage_injects=_stage_injects(root),
        )


def _core_file(root: Path, name: str) -> Path:
    return root / "packages/core/src/ocrrag_core" / name


def _core_module_names(root: Path) -> set[str]:
    core = _core_file(root, "")
    names = {path.stem for path in core.glob("*.py") if path.name != "__init__.py"}
    names |= {
        path.name for path in core.iterdir() if path.is_dir() and not path.name.startswith("__")
    }
    return names


def _dict_keys(root: Path, filename: str, variable: str) -> list[str]:
    tree = ast.parse(_core_file(root, filename).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        elif isinstance(node, ast.Assign):
            target, value = node.targets[0], node.value
        else:
            continue
        if not isinstance(target, ast.Name) or target.id != variable:
            continue
        if isinstance(value, ast.Dict):
            return [
                key.value
                for key in value.keys
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            ]
    return []


def _assigned_names(root: Path, filename: str, variable: str) -> list[str]:
    tree = ast.parse(_core_file(root, filename).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        elif isinstance(node, ast.Assign):
            target = node.targets[0]
            value = node.value
        else:
            continue
        if not (isinstance(target, ast.Name) and target.id == variable):
            continue
        if isinstance(value, ast.Call) and value.args:
            value = value.args[0]
        if isinstance(value, ast.Set | ast.Tuple | ast.List):
            return [
                item.value
                for item in value.elts
                if isinstance(item, ast.Constant) and isinstance(item.value, str)
            ]
    return []


def _port_names(root: Path) -> list[str]:
    return _dict_keys(root, "ports.py", "PORTS")


def _class_fields(root: Path, filename: str, class_name: str) -> list[str]:
    """Declared annotated fields of a class in a core file."""
    tree = ast.parse(_core_file(root, filename).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return [
                stmt.target.id
                for stmt in node.body
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
            ]
    return []


def _stage_injects(root: Path) -> dict[str, tuple[str, ...]]:
    """`STAGE_KINDS[port].injects` as written, so ARCH032 can compare it with the code."""
    tree = ast.parse(_core_file(root, "stage_kinds.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        elif isinstance(node, ast.Assign):
            target, value = node.targets[0], node.value
        else:
            continue
        if not (isinstance(target, ast.Name) and target.id == "STAGE_KINDS"):
            continue
        if not isinstance(value, ast.Dict):
            return {}
        out: dict[str, tuple[str, ...]] = {}
        for key, item in zip(value.keys, value.values, strict=True):
            if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                continue
            if not (isinstance(item, ast.Call) and isinstance(item.func, ast.Name)):
                continue
            names: tuple[str, ...] = ()
            for keyword in item.keywords:
                if keyword.arg != "injects" or not isinstance(keyword.value, ast.Tuple):
                    continue
                names = tuple(
                    element.value
                    for element in keyword.value.elts
                    if isinstance(element, ast.Constant) and isinstance(element.value, str)
                )
            out[key.value] = names
        return out
    return {}


def _options_fields(root: Path) -> dict[str, tuple[str, ...]]:
    """`*Options` pydantic models and their declared fields, from core types.py."""
    tree = ast.parse(_core_file(root, "types.py").read_text(encoding="utf-8"))
    out: dict[str, tuple[str, ...]] = {}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or not node.name.endswith("Options"):
            continue
        fields = tuple(
            stmt.target.id
            for stmt in node.body
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
        )
        out[node.name] = fields
    return out


# --- repo rules ------------------------------------------------------------


def _check_conformance(repo: Repo) -> list[Violation]:
    """Each port has a conformance module exporting `check_<port>`."""
    out: list[Violation] = []
    conf = repo.root / "packages/core/src/ocrrag_core/conformance"
    for port in sorted(repo.ports):
        module = conf / f"{port}.py"
        if not module.exists():
            out.append(Violation(module, 1, "ARCH011", f"no conformance suite for port '{port}'"))
            continue
        tree = ast.parse(module.read_text(encoding="utf-8"))
        exports = {
            node.name
            for node in tree.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        if f"check_{port}" not in exports:
            out.append(
                Violation(
                    module,
                    1,
                    "ARCH011",
                    f"conformance/{port}.py exports no check_{port}() function",
                )
            )
    for module in sorted(conf.glob("*.py")):
        if module.stem == "__init__" or module.stem in repo.ports:
            continue
        # `conformance/plugin.py` is a shared helper; a suite for a retired port is not.
        functions = {
            node.name
            for node in ast.parse(module.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        if f"check_{module.stem}" in functions:
            out.append(
                Violation(
                    module,
                    1,
                    "ARCH011",
                    f"conformance/{module.stem}.py has no port '{module.stem}' in PORTS",
                )
            )
    return out


def _check_entry_points(repo: Repo) -> list[Violation]:
    out: list[Violation] = []
    for package in repo.packages:
        if not package.dir_name.startswith("plugin-"):
            continue
        groups = [group for group in package.entry_points if group.startswith("ocrrag.")]
        if not groups:
            out.append(
                Violation(
                    package.path / "pyproject.toml",
                    1,
                    "ARCH012",
                    "plugin declares no 'ocrrag.<port>' entry point",
                )
            )
            continue
        for group, entries in package.entry_points.items():
            if not group.startswith("ocrrag."):
                continue
            port = group.removeprefix("ocrrag.")
            if port not in repo.ports:
                out.append(
                    Violation(
                        package.path / "pyproject.toml",
                        1,
                        "ARCH012",
                        f"entry point group '{group}' names unknown port '{port}'",
                    )
                )
            if not entries:
                out.append(
                    Violation(
                        package.path / "pyproject.toml",
                        1,
                        "ARCH012",
                        f"entry point group '{group}' is empty",
                    )
                )
    return out


def _check_port_stage_map(repo: Repo) -> list[Violation]:
    """Every port is either a stage or a documented capability, and never both."""
    out: list[Violation] = []
    where = repo.root / "packages/core/src/ocrrag_core/stage_kinds.py"
    for port in sorted(repo.stage_kinds - repo.ports):
        out.append(Violation(where, 1, "ARCH019", f"stage kind '{port}' has no port in PORTS"))
    for port in sorted(repo.capability_ports - repo.ports):
        out.append(Violation(where, 1, "ARCH019", f"capability port '{port}' has no port in PORTS"))
    for port in sorted(repo.capability_ports & repo.stage_kinds):
        out.append(
            Violation(
                where,
                1,
                "ARCH019",
                f"port '{port}' is both a stage and a capability - pick one",
            )
        )
    for port in sorted(repo.ports - repo.stage_kinds - repo.capability_ports):
        out.append(
            Violation(
                where,
                1,
                "ARCH019",
                f"port '{port}' is neither a stage kind nor a capability port",
            )
        )
    return out


def _check_plugin_deps(repo: Repo) -> list[Violation]:
    """`PluginDeps` is a closed set: every field is injected, every injection is a field."""
    where = _core_file(repo.root, "ports.py")
    injected = {name for names in repo.stage_injects.values() for name in names}
    out: list[Violation] = []
    for field_name in sorted(repo.plugin_deps_fields - injected):
        out.append(
            Violation(
                where,
                1,
                "ARCH032",
                f"PluginDeps.{field_name} is never injected - wire it in stage_kinds or delete it",
            )
        )
    for field_name in sorted(injected - repo.plugin_deps_fields):
        out.append(
            Violation(
                where,
                1,
                "ARCH032",
                f"stage injects '{field_name}' but PluginDeps has no such field",
            )
        )
    return out


def _field_reads(tree: ast.Module) -> set[str]:
    """Names the file actually reads: attribute loads, `x["key"]`, `mapping.get("key")`."""
    reads: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            if isinstance(node.ctx, ast.Load):
                reads.add(node.attr)
        elif isinstance(node, ast.Subscript):
            key = node.slice
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                reads.add(key.value)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"get", "pop", "setdefault"}
            and node.args
        ):
            key = node.args[0]
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                reads.add(key.value)
    return reads


def _check_service_spec_access(repo: Repo) -> list[Violation]:
    """A use case asks the pipeline, not the spec or a plugin's config (ADR-0056)."""
    out: list[Violation] = []
    for path in sorted((repo.root / "services/src").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Attribute) or not isinstance(node.ctx, ast.Load):
                continue
            if node.attr not in {"spec", "config"}:
                continue
            out.append(
                Violation(
                    path,
                    node.lineno,
                    "ARCH034",
                    f"services read '.{node.attr}' - ask the pipeline or the port for data",
                )
            )
    return out


def _check_service_core_imports(repo: Repo) -> list[Violation]:
    """`services` imports the public core surface, not its private modules."""
    out: list[Violation] = []
    for path in sorted((repo.root / "services/src").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            module = ""
            if isinstance(node, ast.ImportFrom) and node.level == 0:
                module = node.module or ""
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("ocrrag_core."):
                        out.append(
                            Violation(
                                path,
                                node.lineno,
                                "ARCH035",
                                f"services import '{alias.name}' - use the ocrrag_core root",
                            )
                        )
                continue
            else:
                continue
            if module.startswith("ocrrag_core."):
                out.append(
                    Violation(
                        path,
                        node.lineno,
                        "ARCH035",
                        f"services import '{module}' - use the ocrrag_core root",
                    )
                )
    return out


def _check_dead_options(repo: Repo) -> list[Violation]:
    """A config field nobody reads is a promise the core does not keep.

    Only real reads count: an attribute load, a `x["key"]` lookup, or `get`/`pop`/
    `setdefault` with a literal key. An assignment target, a docstring or a log message
    that happens to contain the field name is not a read.
    """
    used: set[str] = set()
    for path in _source_files(repo.root):
        if path == _core_file(repo.root, "types.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        used.update(_field_reads(tree))
    where = _core_file(repo.root, "types.py")
    out: list[Violation] = []
    for model, fields in sorted(repo.options_fields.items()):
        for name in fields:
            if name in used:
                continue
            out.append(
                Violation(
                    where,
                    1,
                    "ARCH020",
                    f"{model}.{name} is never read - wire it or delete it",
                )
            )
    return out


def _latest_contract(repo: Repo) -> Path | None:
    """The highest `ports@N.md` describing the whole core is the current contract.

    A page about one port (`port: store`, `ports@7.md`) is a store contract, not the
    index of every port: it must not be mistaken for the newest core page.
    """
    pages = []
    for path in (repo.root / "docs/contracts").glob("ports@*.md"):
        version = path.stem.split("@", 1)[1]
        head = path.read_text(encoding="utf-8").split("---", 2)[1]
        if version.isdigit() and "port: core" in head:
            pages.append((int(version), path))
    return max(pages)[1] if pages else None


def _check_contract_docs(repo: Repo) -> list[Violation]:
    """The newest contract page must list exactly the ports the code registers."""
    docs = _latest_contract(repo)
    if docs is None:
        missing = repo.root / "docs/contracts/ports@2.md"
        return [Violation(missing, 1, "ARCH023", "no docs/contracts/ports@N.md contract page")]
    text = docs.read_text(encoding="utf-8")
    ports_section = text.split("## Ports", 1)[-1]
    documented = {
        line.removeprefix("port:").strip()
        for line in ports_section.splitlines()
        if line.startswith("port:")
    }
    out: list[Violation] = []
    for port in sorted(repo.ports - documented):
        out.append(
            Violation(docs, 1, "ARCH023", f"port '{port}' is in PORTS but not in the contract")
        )
    for port in sorted(documented - repo.ports):
        out.append(Violation(docs, 1, "ARCH023", f"contract documents port '{port}' not in PORTS"))
    return out


PACKAGE_KINDS = ("core", "eval")


def _check_package_kind(repo: Repo) -> list[Violation]:
    """A new top-level package kind is a decision, not an accident.

    `core` and `eval` are singletons, `plugin-*` implements a port, `lib-*` is shared
    code, `session-*` is an app-level adapter. Anything else needs a rule first.
    """
    return [
        Violation(
            package.path,
            1,
            "ARCH029",
            f"unknown package kind '{package.dir_name}' - expected core, eval, "
            "plugin-*, lib-* or session-*",
        )
        for package in repo.packages
        if package.dir_name not in PACKAGE_KINDS
        and not package.dir_name.startswith(("plugin-", "lib-", "session-"))
    ]


def _check_package_layout(repo: Repo) -> list[Violation]:
    """Directory, project name and importable module agree; plugins follow `plugin-<slug>`."""
    out: list[Violation] = []
    for package in repo.packages:
        pyproject = package.path / "pyproject.toml"
        expected_project = f"ocrrag-{package.dir_name}"
        if package.project_name != expected_project:
            out.append(
                Violation(
                    pyproject,
                    1,
                    "ARCH025",
                    f"project name '{package.project_name}' does not match directory "
                    f"'{package.dir_name}' (expected '{expected_project}')",
                )
            )
        expected_module = "ocrrag_" + package.dir_name.replace("-", "_")
        if package.modules != (expected_module,):
            out.append(
                Violation(
                    pyproject,
                    1,
                    "ARCH025",
                    f"wheel packages {list(package.modules)} != ['{expected_module}']",
                )
            )
    return out


def _check_plugin_conformance(repo: Repo) -> list[Violation]:
    """A plugin that never calls the conformance suite is only type-compatible.

    Any `check_<port>(...)` call in the plugin's tests counts; how the plugin builds the
    arguments is its business.
    """
    out: list[Violation] = []
    for package in repo.packages:
        if not package.dir_name.startswith("plugin-"):
            continue
        calls: set[str] = set()
        for path in (package.path / "tests").rglob("test_*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    name = _call_name(node)
                    if name.startswith("check_"):
                        calls.add(name.removeprefix("check_"))
        for port in package.ports:
            if port not in calls:
                out.append(
                    Violation(
                        package.path / "tests",
                        1,
                        "ARCH026",
                        f"plugin implements '{port}' but never calls check_{port}()",
                    )
                )
    return out


def _requirement_name(requirement: str) -> str:
    """`psycopg[binary,pool]>=3.2,<4` -> `psycopg`."""
    return requirement.split("[")[0].split(">")[0].split("<")[0].split("=")[0].strip()


def _normalize_dist(name: str) -> str:
    return name.lower().replace("_", "-")


_MODULE_DISTRIBUTIONS: dict[str, frozenset[str]] | None = None


def _module_distributions() -> dict[str, frozenset[str]]:
    """Top-level module -> distribution names that ship it, from installed metadata."""
    global _MODULE_DISTRIBUTIONS
    if _MODULE_DISTRIBUTIONS is None:
        _MODULE_DISTRIBUTIONS = {
            module: frozenset(_normalize_dist(dist) for dist in dists)
            for module, dists in packages_distributions().items()
        }
    return _MODULE_DISTRIBUTIONS


def _check_declared_dependencies(repo: Repo) -> list[Violation]:
    """Every import - workspace member or PyPI distribution - must be declared.

    `uv` resolves every workspace member into one environment, so a missing
    `dependencies` entry passes locally and breaks a wheel install. The same is true for
    a third-party package that is only present as somebody else's transitive dependency:
    it works until that parent changes or the wheel is installed alone.

    An extra counts as declared: `paddleocr` is imported inside `build_recognizer` behind
    `except ImportError` and offered as `[paddle]`, which is a promise to the user, only a
    lighter base install.
    """
    module_to_project = {
        module: package.project_name for package in repo.packages for module in package.modules
    }
    installed = _module_distributions()
    out: list[Violation] = []
    for package in repo.packages:
        declared = package.declared
        own = set(package.modules)
        for path in sorted((package.path / "src").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for module, line in _imports(tree):
                top = module.split(".")[0]
                if top in own:
                    continue
                project = module_to_project.get(top)
                if project is not None:
                    if project in declared:
                        continue
                    out.append(
                        Violation(
                            path,
                            line,
                            "ARCH028",
                            f"imports '{top}' but {package.project_name} does not depend on "
                            f"'{project}'",
                        )
                    )
                    continue
                if top == "__future__" or top in sys.stdlib_module_names:
                    continue
                dists = installed.get(top)
                if not dists or dists & declared:
                    continue
                names = ", ".join(f"'{dist}'" for dist in sorted(dists))
                out.append(
                    Violation(
                        path,
                        line,
                        "ARCH028",
                        f"imports '{top}' from {names} but {package.project_name} does not "
                        f"depend on it",
                    )
                )
    return out


def _check_entry_point_targets(repo: Repo) -> list[Violation]:
    """`module:attr` must resolve inside the plugin's own module."""
    out: list[Violation] = []
    for package in repo.packages:
        if not package.dir_name.startswith("plugin-"):
            continue
        for group, entries in package.entry_points.items():
            for name, target in entries.items():
                where = package.path / "pyproject.toml"
                module_path, _, attr = target.partition(":")
                if not attr:
                    out.append(
                        Violation(
                            where,
                            1,
                            "ARCH027",
                            f"entry point '{group}:{name}' = '{target}' has no ':attr'",
                        )
                    )
                    continue
                root_module = module_path.split(".")[0]
                if root_module not in package.modules:
                    out.append(
                        Violation(
                            where,
                            1,
                            "ARCH027",
                            f"entry point '{group}:{name}' points at '{root_module}', "
                            f"not at this package {list(package.modules)}",
                        )
                    )
                    continue
                if not _target_exists(package, module_path, attr):
                    out.append(
                        Violation(
                            where,
                            1,
                            "ARCH027",
                            f"entry point '{group}:{name}' target '{target}' does not resolve",
                        )
                    )
    return out


def _target_exists(package: Package, module_path: str, attr: str) -> bool:
    relative = module_path.split(".")
    base = package.path / "src"
    candidates = [
        base.joinpath(*relative).with_suffix(".py"),
        base.joinpath(*relative, "__init__.py"),
    ]
    for candidate in candidates:
        if not candidate.exists():
            continue
        tree = ast.parse(candidate.read_text(encoding="utf-8"), filename=str(candidate))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                if node.name == attr:
                    return True
            elif isinstance(node, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id == attr for t in node.targets):
                    return True
            elif isinstance(node, ast.ImportFrom) and any(
                alias.asname == attr or alias.name == attr for alias in node.names
            ):
                return True
    return False


REPO_RULES: tuple[RepoRule, ...] = (
    RepoRule("ARCH011", "every port has a conformance suite", _check_conformance),
    RepoRule(
        "ARCH012",
        "every plugin declares valid `ocrrag.<port>` entry points",
        _check_entry_points,
    ),
    RepoRule("ARCH019", "ports, stage kinds and capability ports agree", _check_port_stage_map),
    RepoRule("ARCH020", "no Options field is dead", _check_dead_options),
    RepoRule("ARCH023", "docs/contracts ports list matches PORTS", _check_contract_docs),
    RepoRule(
        "ARCH025",
        "package directory, project name and module agree",
        _check_package_layout,
    ),
    RepoRule(
        "ARCH026",
        "every plugin runs the conformance suite of each port",
        _check_plugin_conformance,
    ),
    RepoRule(
        "ARCH027",
        "entry point targets resolve inside the plugin",
        _check_entry_point_targets,
    ),
    RepoRule(
        "ARCH028",
        "every import, workspace or third-party, is a declared dependency",
        _check_declared_dependencies,
    ),
    RepoRule("ARCH029", "every package directory is a known kind", _check_package_kind),
    RepoRule("ARCH032", "PluginDeps fields and stage injects agree", _check_plugin_deps),
    RepoRule(
        "ARCH034",
        "services must not read the spec or a plugin's config",
        _check_service_spec_access,
    ),
    RepoRule(
        "ARCH035",
        "services may import only the public core surface",
        _check_service_core_imports,
    ),
)


def analyze_repo(repo: Repo) -> list[Violation]:
    return _unique(violation for rule in REPO_RULES for violation in rule.check(repo))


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


def _front_matter(text: str) -> str:
    """The YAML block between the first two `---` lines, or an empty string."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ""
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return "\n".join(lines[1:index])
    return ""


def _is_active(text: str) -> bool:
    front = _front_matter(text)
    return "status: doing" in front or "status: review" in front


def _scopes_in(text: str) -> list[str]:
    """Scopes declared in a task's front matter.

    Body prose is not a scope declaration: a bullet in the description that happens to
    contain a slash must not widen what the task may touch. Status is a separate
    question, answered by `_is_active`.
    """
    front = _front_matter(text)
    scopes: list[str] = []
    inside = False
    for line in front.splitlines():
        stripped = line.strip()
        if stripped == "scope:":
            inside = True
            continue
        if not inside:
            continue
        if stripped.startswith("- "):
            scopes.append(stripped.removeprefix("- ").strip())
        elif stripped:
            inside = False
    return scopes


def _git(args: list[str]) -> str:
    # git speaks UTF-8; without `encoding` Windows decodes it as cp1251, the reader thread
    # dies on the first Cyrillic task title and `stdout` comes back as None.
    result = subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False
    )
    if result.returncode != 0:
        raise SystemExit(f"arch_check: git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def _task_scopes(ref: str | None = None) -> list[str]:
    """Scopes of the active tasks in the working tree, or in `ref` when given."""
    if ref is None:
        return [
            scope
            for path in sorted((ROOT / "docs/tasks").glob("*.md"))
            for text in [path.read_text(encoding="utf-8")]
            if _is_active(text)
            for scope in _scopes_in(text)
        ]
    scopes: list[str] = []
    for path in _git(["ls-tree", "--name-only", "-r", ref, "docs/tasks"]).splitlines():
        if not path.endswith(".md"):
            continue
        text = _git(["show", f"{ref}:{path}"])
        if _is_active(text):
            scopes.extend(_scopes_in(text))
    return scopes


def _closing_task_scopes(changed: Iterable[str]) -> list[str]:
    """Scopes of tasks this branch edits, whatever their status now.

    A task that reaches `status: done` in the same branch must still cover the files it
    touched, including the commit that closes it.
    """
    scopes: list[str] = []
    for path in changed:
        if not path.startswith("docs/tasks/") or not path.endswith(".md"):
            continue
        local = ROOT / path
        text = (
            local.read_text(encoding="utf-8") if local.exists() else _git(["show", f"HEAD:{path}"])
        )
        scopes.extend(_scopes_in(text))
    return scopes


def _resolve_ref(base: str) -> str:
    """`main` -> `origin/main` when the local branch is not fetched (CI PR checkouts)."""
    for candidate in (base, f"origin/{base}"):
        result = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if result.returncode == 0:
            return candidate
    raise SystemExit(
        f"arch_check: base ref '{base}' not found - pass --base <ref> or fetch it first"
    )


def _changed_files(base: str | None) -> list[str]:
    """Files a task touched: staged now, plus everything committed on the branch.

    `base...HEAD` is the merge base, so merging main into the branch does not make the
    whole merged history look like this task's work.
    """
    args = [["diff", "--cached", "--name-only", "--diff-filter=ACMR"]]
    if base:
        args.append(["diff", "--name-only", "--diff-filter=ACMR", f"{_resolve_ref(base)}...HEAD"])
    files: set[str] = set()
    for command in args:
        files.update(line for line in _git(command).splitlines() if line)
    return sorted(files)


def _glob_matches(path: str, patterns: Iterable[str]) -> bool:
    """`packages/core/**` globs, `docs/` directory prefixes and exact file names."""
    return any(
        fnmatch.fnmatch(path, pattern) or (pattern.endswith("/") and path.startswith(pattern))
        for pattern in patterns
    )


def check_scope(base: str | None = None) -> list[Violation]:
    changed = _changed_files(base)
    if not changed:
        return []
    scopes = list(_task_scopes())
    if base:
        scopes.extend(_task_scopes(_resolve_ref(base)))
    scopes.extend(_closing_task_scopes(changed))
    allowed = (*ALWAYS_ALLOWED, *scopes)
    return [
        Violation(
            ROOT / path,
            1,
            "ARCH013",
            "changed file is outside every active task scope (docs/tasks/*.md)",
        )
        for path in changed
        if not _glob_matches(path, allowed)
    ]


# --- cli -------------------------------------------------------------------

Format = Literal["text", "github", "json"]
SCOPE_RULE = RepoRule("ARCH013", "changed files stay inside the active task scope", lambda repo: [])


def _all_codes() -> list[str]:
    return sorted({rule.code for rule in (*RULES, *REPO_RULES, SCOPE_RULE)})


def _selector(select: str | None, ignore: str | None) -> Callable[[str], bool]:
    def split(value: str | None) -> set[str]:
        return {item.strip().upper() for item in (value or "").split(",") if item.strip()}

    wanted, skipped = split(select), split(ignore)
    unknown = (wanted | skipped) - set(_all_codes())
    if unknown:
        raise SystemExit(f"arch_check: unknown rule code(s): {', '.join(sorted(unknown))}")
    return lambda code: (not wanted or code in wanted) and code not in skipped


def _list_rules() -> None:
    for rule in sorted((*RULES, *REPO_RULES, SCOPE_RULE), key=lambda rule: rule.code):
        print(f"{rule.code}  {rule.title}")


def _emit(violations: list[Violation], fmt: Format) -> None:
    if fmt == "json":
        print(json.dumps([violation.as_json() for violation in violations], indent=2))
        return
    for violation in violations:
        print(violation.as_github() if fmt == "github" else violation.as_text())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ocrrag architecture fitness functions")
    parser.add_argument("--list", action="store_true", help="print every rule and exit")
    parser.add_argument("--select", metavar="CODES", help="only these codes (comma separated)")
    parser.add_argument("--ignore", metavar="CODES", help="all rules except these codes")
    parser.add_argument(
        "--format", choices=("text", "github", "json"), default="text", help="output format"
    )
    parser.add_argument("--scope", action="store_true", help="also check task scope (ARCH013)")
    parser.add_argument(
        "--base", metavar="REF", help="scope against `REF...HEAD` instead of staged"
    )
    args = parser.parse_args(argv)

    if args.list:
        _list_rules()
        return 0

    if args.select and "ARCH013" in args.select.upper():
        args.scope = True  # selecting the scope rule without --scope would be a silent no-op
    if args.base:
        args.scope = True  # `--base` without `--scope` would also be a silent no-op
    allowed = _selector(args.select, args.ignore)
    repo = Repo.load(ROOT)

    violations = [
        violation
        for source in (
            Source.parse(path, core_modules=repo.core_modules) for path in _source_files()
        )
        for violation in analyze_source(source)
    ]
    violations.extend(analyze_repo(repo))
    if args.scope:
        violations.extend(check_scope(args.base))
    violations = [violation for violation in violations if allowed(violation.code)]
    violations.sort(key=lambda violation: (violation.rel, violation.line, violation.code))

    _emit(violations, args.format)
    if not violations:
        return 0
    print(f"\n{len(violations)} architecture violation(s)", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
