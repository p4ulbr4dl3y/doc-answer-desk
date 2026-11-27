#!/usr/bin/env python3
"""Export the wire vocabulary the web client would otherwise re-invent.

The HTTP schema says what a field *is*; it cannot say which tokens a field may hold when
that field is a free `str` on the wire (`Block.type`, `AgentStepView.kind`,
`JobStatus.stage`, `PageReviewView.reasons`), and it does not carry the closed sets that
live beside it (`IngestKind` is a `StrEnum` in `services`, scopes in `services.keys`, the doubt
words in `lib-layout`, the upload formats in `lib-storage`). A client that needs those
tokens today copies them, and the copy is what rots: ADR-0065 moved the provenance list to
the server exactly because a second client must not re-invent it, and the copy in the
browser outlived the move.

This script turns them into one committed TypeScript module. The web build then *imports*
the vocabulary instead of restating it, and `scripts/docs_check.py` fails when the file is
stale - the same gate `schema.d.ts` already has (`make ui-types` + `git diff --exit-code`).

Values are read statically, not imported: the tokens live in five packages, and importing
them would pull pillow and psycopg into a step that compares string lists.
`tests/test_wire_vocab.py` imports the same names and asserts the two readings agree, so
the extractor below cannot drift from the modules it reads.

What belongs here: closed token sets and numeric bounds an adapter must enforce
identically. What does not: display words. A Russian sentence is the adapter's, and a
server selling one would be ARCH033 in reverse; `apps/web/src/lib` keeps the language and
takes the tokens from here.

Usage:
    python scripts/export_wire_vocab.py            # write the file
    python scripts/export_wire_vocab.py --check    # fail when it is stale
"""

from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "apps" / "web" / "src" / "lib" / "wire.ts"

CORE_TYPES = ROOT / "packages" / "core" / "src" / "ocrrag_core" / "types.py"
CORE_STAGES = ROOT / "packages" / "core" / "src" / "ocrrag_core" / "stage_kinds.py"
LAYOUT_REVIEW = ROOT / "packages" / "lib-layout" / "src" / "ocrrag_lib_layout" / "review.py"
STORAGE_UPLOADS = ROOT / "packages" / "lib-storage" / "src" / "ocrrag_lib_storage" / "uploads.py"
SERVICES_POLICY = ROOT / "services" / "src" / "ocrrag_services" / "policy.py"
JOBS_MODEL = ROOT / "services" / "src" / "ocrrag_services" / "jobs" / "model.py"
KEYS_MODEL = ROOT / "services" / "src" / "ocrrag_services" / "keys" / "model.py"
SERVICES_JOURNAL = ROOT / "services" / "src" / "ocrrag_services" / "journal.py"
CORE_TITLES = ROOT / "packages" / "core" / "src" / "ocrrag_core" / "titles.py"
SESSION_LOG = ROOT / "packages" / "session-jsonl" / "src" / "ocrrag_session_jsonl" / "log.py"


# --- a reader for module-level constants, without importing the module --------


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


# --- the module ---------------------------------------------------------------

HEADER = """/**
 * The tokens and bounds the API closes, generated from the Python that owns them.
 *
 * Do not edit: `make ui-types` writes this file from `scripts/export_wire_vocab.py`, and
 * `make ui-check` fails when the committed copy is stale. See ADR-0077.
 *
 * It lives in `lib/` and not in `api/` because it is not network code: it is a table of
 * tokens and numbers, and `lib` is where a screen looks for a fact it must not restate.
 *
 * A screen reads this instead of restating a list: a token the server accepts and the web
 * does not know is the difference between a feature and a broken switch, and the OpenAPI
 * schema cannot express it - `IngestKind` and `KNOWN_SCOPES` are closed sets in code, and
 * `Block.type` is a free `string` on the stored-page route.
 *
 * Display words are not here. A Russian sentence is the adapter's (`src/lib`); this module
 * answers only "which tokens exist" and "how far may a number go".
 */
"""


def _array(values: list[str]) -> str:
    """An `as const` tuple, one token per line, so a diff names the token that moved.

    `// prettier-ignore` is part of the output: the web formatter would fold a short list
    into one line, and then adding a token rewrites the line instead of adding one, which
    is exactly the diff a reviewer needs to read.
    """
    lines = [f"  '{value}'," for value in values]
    return "\n".join(["[", *lines, "] as const"])


def render() -> str:
    blocks: list[str] = [HEADER.rstrip("\n"), ""]

    def emit(name: str, doc: str, values: list[str]) -> None:
        blocks.extend(
            [f"/** {doc} */", "// prettier-ignore", f"export const {name} = {_array(values)}", ""]
        )

    emit(
        "BLOCK_TYPES",
        "`BlockType` (core): what OCR may call a block on the wire.",
        tokens(CORE_TYPES, "BlockType"),
    )
    emit(
        "STEP_KINDS",
        "`StepKind` (core): every move a turn reports, in vocabulary order.",
        tokens(CORE_TYPES, "StepKind"),
    )
    emit(
        "SCORE_KINDS",
        "`ScoreKind` (core): how a hit was scored; two kinds are never compared.",
        tokens(CORE_TYPES, "ScoreKind"),
    )
    emit(
        "SOURCE_KINDS",
        "`SourceKind` (core): how bytes entered the index; `''` means it was not recorded.",
        tokens(CORE_TYPES, "SourceKind"),
    )
    emit(
        "TITLE_SOURCES",
        "`TitleSource` (core): whose name is on the document; `''` means neither.",
        tokens(CORE_TYPES, "TitleSource"),
    )
    emit(
        "INGEST_STAGES",
        "`IngestStage` (core): the step an ingest is about to run.",
        tokens(CORE_TYPES, "IngestStage"),
    )
    emit(
        "INGEST_NOTICE_KINDS",
        "`IngestNoticeKind` (core): why an ingest departed from the plain path.",
        tokens(CORE_TYPES, "IngestNoticeKind"),
    )
    emit(
        "STAGE_PORTS",
        "`STAGE_KINDS` (core): the ports a spec may compose, in composition order.",
        tokens(CORE_STAGES, "STAGE_KINDS"),
    )
    emit(
        "CAPABILITY_PORTS",
        "`CAPABILITY_PORTS` (core): ports a stage may implement but never composes alone.",
        tokens(CORE_STAGES, "CAPABILITY_PORTS"),
    )
    emit(
        "INGEST_KINDS",
        "`IngestKind` (services): what a job on the queue can be; a turn is not one of them.",
        tokens(JOBS_MODEL, "IngestKind"),
    )
    emit(
        "JOB_STATES",
        "`JobState` (services): the states a job moves through.",
        tokens(JOBS_MODEL, "JobState"),
    )
    emit(
        "DOUBT_REASONS",
        "`DOUBT_ORDER` (lib-layout): why a page is worth a look, worst first.",
        tokens(LAYOUT_REVIEW, "DOUBT_ORDER"),
    )
    emit(
        "SCOPES",
        "`KNOWN_SCOPES` (services.keys): every right a key may be granted.",
        tokens(KEYS_MODEL, "KNOWN_SCOPES"),
    )
    emit(
        "ORIGIN_TOKENS",
        "`ORIGIN_TOKENS` (services.policy): the origin buckets a corpus filter may name.",
        tokens(SERVICES_POLICY, "ORIGIN_TOKENS"),
    )
    emit(
        "PROVENANCE_ATTRS",
        (
            "`PROVENANCE_ATTRS` (services.policy): "
            "`attrs` keys that are the pipeline's, not a reader's."
        ),
        tokens(SERVICES_POLICY, "PROVENANCE_ATTRS"),
    )
    emit(
        "UPLOAD_MEDIA_TYPES",
        "`UPLOAD_MEDIA_TYPES` (lib-storage): the formats an upload may be.",
        tokens(STORAGE_UPLOADS, "UPLOAD_MEDIA_TYPES"),
    )
    bounds = {
        "maxFeedbackCommentChars": (SERVICES_POLICY, "MAX_FEEDBACK_COMMENT_CHARS", "Comment size."),
        "maxUploadBytes": (STORAGE_UPLOADS, "MAX_UPLOAD_BYTES", "lib-storage: bytes of one file."),
        "minSearchK": (SERVICES_POLICY, "MIN_SEARCH_K", "services.policy: smallest window."),
        "defaultSearchK": (SERVICES_POLICY, "DEFAULT_SEARCH_K", "services.policy: default window."),
        "maxSearchK": (SERVICES_POLICY, "MAX_SEARCH_K", "services.policy: widest window."),
        "maxSearchCandidates": (
            SERVICES_POLICY,
            "MAX_SEARCH_CANDIDATES",
            "services.policy: pool a reranker may see.",
        ),
        "defaultPageSize": (SERVICES_POLICY, "DEFAULT_PAGE_SIZE", "services.policy: one page."),
        "maxPageSize": (SERVICES_POLICY, "MAX_PAGE_SIZE", "services.policy: largest page."),
        "defaultPageMaxSide": (
            SERVICES_POLICY,
            "DEFAULT_PAGE_MAX_SIDE",
            "services.policy: default raster long side.",
        ),
        "maxPageMaxSide": (
            SERVICES_POLICY,
            "MAX_PAGE_MAX_SIDE",
            "services.policy: largest raster long side.",
        ),
        "maxTitleLength": (
            CORE_TITLES,
            "MAX_TITLE_LENGTH",
            "core.titles: characters in a document name the server accepts.",
        ),
        "maxDocumentTitleChars": (
            SERVICES_POLICY,
            "MAX_DOCUMENT_TITLE_CHARS",
            "services.policy: characters in a rename the server accepts.",
        ),
        "sessionTitleChars": (
            SERVICES_JOURNAL,
            "TITLE_CHARS",
            "services.journal: characters in a dialogue name.",
        ),
        "maxDocumentAttrs": (
            SERVICES_POLICY,
            "MAX_DOCUMENT_ATTRS",
            "services.policy: tags one document may carry.",
        ),
        "maxDocumentAttrChars": (
            SERVICES_POLICY,
            "MAX_DOCUMENT_ATTR_CHARS",
            "services.policy: characters in one tag.",
        ),
        "maxFilterDocuments": (
            SERVICES_POLICY,
            "MAX_FILTER_DOCUMENTS",
            "services.policy: documents one filter may name.",
        ),
        "defaultKeyTtlDays": (
            KEYS_MODEL,
            "DEFAULT_KEY_TTL_DAYS",
            "services.keys: lifetime of a key issued without one.",
        ),
        "maxKeyTtlDays": (
            KEYS_MODEL,
            "DEFAULT_MAX_KEY_TTL_DAYS",
            "services.keys: the ceiling a deployment may lower; `/info` has the real one.",
        ),
    }
    blocks.extend(
        [
            (
                "/** The bounds every adapter enforces identically: "
                "a client prefilters, never guesses. */"
            ),
            "export const BOUNDS = {",
        ]
    )
    for key, (path, name, doc) in bounds.items():
        blocks.extend([f"  /** {doc} */", f"  {key}: {number(path, name)},"])
    blocks.extend(["}", ""])

    # A pattern is exported as a string, not as a regular expression: the client compiles
    # it, so a change on the server reaches the browser as a change here and never as two
    # spellings of one rule that disagree about a hyphen.
    blocks.extend(
        [
            "/** Server-side patterns a client compiles instead of restating. */",
            "export const PATTERNS = {",
            "  /** packages/session-jsonl: what a session id may be; the client mints some. */",
            f"  sessionId: '{text(SESSION_LOG, 'SESSION_ID_PATTERN')}',",
            "}",
            "",
        ]
    )
    return "\n".join(blocks)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="export the web wire vocabulary")
    parser.add_argument(
        "--check", action="store_true", help="exit 1 when the committed file is stale"
    )
    args = parser.parse_args(argv)

    try:
        rendered = render()
    except Unreadable as error:
        print(f"wire vocabulary: {error}", file=sys.stderr)
        return 2

    if args.check:
        if not TARGET.exists():
            print(f"wire vocabulary: {TARGET} is missing, run `make ui-types`", file=sys.stderr)
            return 1
        if TARGET.read_text(encoding="utf-8") != rendered:
            where = TARGET.relative_to(ROOT)
            print(f"wire vocabulary: {where} is stale, run `make ui-types`", file=sys.stderr)
            return 1
        return 0

    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(rendered, encoding="utf-8")
    print(f"wrote {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
