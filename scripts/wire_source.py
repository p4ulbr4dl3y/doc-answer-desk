"""Read a module-level constant out of the source, without importing the module.

`export_wire_vocab` needs the *values* of constants that live in five packages, and
importing them would pull pillow and psycopg into a step that compares string lists. This
reader parses the file instead: literals, closed token sets, tuples, arithmetic on names,
and the one re-export hop (`from ocrrag_core import MAX_TITLE_LENGTH` lands on
`titles.py`).

It is a separate module because it is a separate reason to change: a new way a constant is
declared is a change here, not in the table of what the web client should be told. What it
cannot read, it refuses loudly (`Unreadable`) instead of guessing — a wrong bound in the
browser is worse than a build that stops.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# The repository root and the roots a `from ocrrag_core import X` may be chased into. The
# caller `configure()`s them before it reads anything, because this module has no opinion
# about where the repository is and a test may point it elsewhere.
ROOT: Path = Path.cwd()
_SEARCH: list[Path] = []


def configure(root: Path, search: list[Path] | None = None) -> None:
    """Where the repository is, and where a package name is looked for."""
    global ROOT, _SEARCH
    ROOT = root
    _SEARCH = (
        search
        if search is not None
        else [
            *sorted(root.glob("packages/*/src")),
            root / "services" / "src",
            root / "apps" / "api" / "src",
        ]
    )


class Unreadable(Exception):
    """A constant that is not a literal the exporter can read: make it literal or extend."""


@dataclass
class Module:
    """One parsed source file: its assignments, its classes, and where its names come from."""

    path: Path
    values: dict[str, ast.expr | ast.ClassDef] = field(default_factory=dict)
    imports: dict[str, tuple[Path, str]] = field(default_factory=dict)

    def resolve(self, name: str, _seen: tuple[str, ...] = ()) -> Any:
        if name in _seen:
            raise Unreadable(f"{self.path.name}: {name} is cyclical ({' -> '.join(_seen)})")
        node = self.values.get(name)
        if node is not None:
            if isinstance(node, ast.ClassDef):
                return _class_tokens(node)
            return _eval(node, self, (*_seen, name))
        imported = self.imports.get(name)
        if imported is not None:
            origin, local = imported
            # The cycle guard is per module: names are not unique across files, and carrying
            # the path over made `MAX_DOCUMENT_TITLE_CHARS = MAX_TITLE_LENGTH` look like
            # `MAX_TITLE_LENGTH` importing itself.
            return load(origin).resolve(local)
        raise Unreadable(f"{self.path.relative_to(ROOT)}: no module-level {name!r}")


_CACHE: dict[Path, Module] = {}


def load(path: Path) -> Module:
    """Parse one file once and index what an exporter needs: names and relative imports."""
    cached = _CACHE.get(path)
    if cached is not None:
        return cached
    module = Module(path)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                module.values[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.value is not None:
                module.values[node.target.id] = node.value
        elif isinstance(node, ast.ClassDef):
            module.values[node.name] = node
        elif isinstance(node, ast.ImportFrom) and node.module and node.level:
            origin = _relative(path, node.level, node.module)
            for alias in node.names:
                module.imports[alias.asname or alias.name] = (origin, alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            # `from ocrrag_core import MAX_TITLE_LENGTH`: a policy constant standing on a
            # core one. Without this the export would refuse a value the repository can
            # read, and the client would be back to copying it.
            for alias in node.names:
                origin = _installed(node.module, alias.name)
                if origin is not None:
                    module.imports[alias.asname or alias.name] = (origin, alias.name)
    _CACHE[path] = module
    return module


def _search_roots() -> list[Path]:
    return [
        *sorted(ROOT.glob("packages/*/src")),
        ROOT / "services" / "src",
        ROOT / "apps" / "api" / "src",
    ]


def _installed(module: str, name: str) -> Path | None:
    """The file that *declares* `name` behind `module`, or `None` outside this tree.

    A package's `__init__` re-exports, and reading it would make the file that renames a
    value look like the file that holds it: `from ocrrag_core import MAX_TITLE_LENGTH` must
    land on `titles.py`, where the number is written, not on the re-export that names it.
    A package is therefore searched for the module that defines the name; a module is
    itself.
    """
    relative = module.replace(".", "/")
    for root in _search_roots():
        candidate = root / f"{relative}.py"
        if candidate.exists():
            return candidate
        package = root / relative
        if not (package / "__init__.py").exists():
            continue
        for child in sorted(package.rglob("*.py")):
            if child.name == "__init__.py":
                continue
            # A file this interpreter cannot parse cannot be the one that declares the
            # name: the export runs on the oldest Python the repository supports.
            try:
                tree = ast.parse(child.read_text(encoding="utf-8"), filename=str(child))
            except SyntaxError:
                continue
            if any(_declares(statement, name) for statement in tree.body):
                return child
    return None


def _declares(statement: ast.stmt, name: str) -> bool:
    """Whether one module-level *value* statement is where `name` gets its value.

    A `Final` annotation with no value is a promise about a name, not the name's definition:
    `MAX_DOCUMENT_TITLE_CHARS: Final[int]` is written in one module and assigned from
    another, and reading the promise as the definition made the export chase its own tail.
    """
    if isinstance(statement, ast.Assign):
        return any(
            isinstance(target, ast.Name) and target.id == name for target in statement.targets
        )
    if isinstance(statement, ast.AnnAssign):
        return (
            isinstance(statement.target, ast.Name)
            and statement.target.id == name
            and statement.value is not None
        )
    return isinstance(statement, ast.ClassDef) and statement.name == name


def _relative(path: Path, level: int, module: str) -> Path:
    """`from .types import x` as a file path, relative to the importing module's package."""
    base = path.parent
    for _ in range(level - 1):
        base = base.parent
    return (base / module.replace(".", "/")).with_suffix(".py")


def _class_tokens(node: ast.ClassDef) -> list[str]:
    """A `StrEnum`: the member values, in declaration order."""
    tokens: list[str] = []
    for statement in node.body:
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target = statement.targets[0]
            if isinstance(target, ast.Name) and isinstance(statement.value, ast.Constant):
                tokens.append(str(statement.value.value))
        elif (
            isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and isinstance(statement.value, ast.Constant)
        ):
            tokens.append(str(statement.value.value))
    if not tokens:
        raise Unreadable(f"{node.name}: a class with no string members is not a token set")
    return tokens


def _literal_tokens(node: ast.Subscript) -> list[str]:
    """`Literal["a", "b"]`, which is how a core token set is declared."""
    value = node.value
    name = value.id if isinstance(value, ast.Name) else getattr(value, "attr", "")
    if name != "Literal":
        raise Unreadable("subscript of something that is not Literal")
    slice_node = node.slice
    elements = slice_node.elts if isinstance(slice_node, ast.Tuple) else [slice_node]
    tokens: list[str] = []
    for element in elements:
        if not isinstance(element, ast.Constant) or not isinstance(element.value, str):
            raise Unreadable("Literal with a non-string member")
        tokens.append(element.value)
    return tokens


def _eval(node: ast.expr, module: Module, seen: tuple[str, ...]) -> Any:
    """The value of a module-level expression, for the shapes these constants are written in."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return module.resolve(node.id, seen)
    if isinstance(node, (ast.Tuple, ast.List)):
        return [_eval(element, module, seen) for element in node.elts]
    if isinstance(node, ast.Set):
        return [_eval(element, module, seen) for element in node.elts]
    if isinstance(node, ast.Dict):
        return [_eval(key, module, seen) for key in node.keys if key is not None]
    if isinstance(node, ast.Subscript):
        return _literal_tokens(node)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        name = node.func.id
        if name in {"frozenset", "set", "tuple", "list", "sorted"}:
            inner = [_eval(arg, module, seen) for arg in node.args]
            items: list[Any] = []
            for item in inner:
                items.extend(item if isinstance(item, list) else [item])
            # A set has no order of its own: sorting is the only reading two runs agree on.
            return sorted(items) if name in {"sorted", "frozenset", "set"} else items
        raise Unreadable(f"unsupported call {name}()")
    if isinstance(node, ast.BinOp):
        left = _eval(node.left, module, seen)
        right = _eval(node.right, module, seen)
        if isinstance(left, int) and isinstance(right, int):
            return _arithmetic(node.op, left, right)
        raise Unreadable("arithmetic on something that is not a number")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        value = _eval(node.operand, module, seen)
        if isinstance(value, int):
            return -value
        raise Unreadable("negation of something that is not a number")
    raise Unreadable(f"unsupported expression: {ast.dump(node)[:60]}")


def _arithmetic(op: ast.operator, left: int, right: int) -> int:
    if isinstance(op, ast.Mult):
        return left * right
    if isinstance(op, ast.Add):
        return left + right
    if isinstance(op, ast.Sub):
        return left - right
    if isinstance(op, ast.FloorDiv):
        return left // right
    raise Unreadable(f"unsupported operator {type(op).__name__}")


def tokens(path: Path, name: str) -> list[str]:
    """A token set as strings, in the order the source declares it."""
    value = load(path).resolve(name)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise Unreadable(f"{path.name}: {name} is not a list of strings: {value!r}")
    return [str(item) for item in value]


def text(path: Path, name: str) -> str:
    """A module-level string constant: a pattern a client compiles, not restates."""
    value = load(path).resolve(name)
    if not isinstance(value, str):
        raise Unreadable(f"{path.name}: {name} is not a string: {value!r}")
    return value


def number(path: Path, name: str) -> int:
    value = load(path).resolve(name)
    if not isinstance(value, int) or isinstance(value, bool):
        raise Unreadable(f"{path.name}: {name} is not an integer: {value!r}")
    return value


