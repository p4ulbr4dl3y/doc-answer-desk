"""Flags every command understands, declared once.

argparse fills a default only for a destination the namespace does not already hold
(`parse_known_args` checks `hasattr`), so the same action can be declared on the root
parser and on every subparser: `ocrrag --json ask ...` and `ocrrag ask ... --json` both
work, and neither declaration clobbers the other. That is why `options` exists instead of
copying eight `add_argument` calls into each module.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path

from ocrrag_services import MAX_SEARCH_CANDIDATES, MAX_SEARCH_K, MIN_SEARCH_K


def _default(suppress: bool, value: object) -> object:
    """`argparse.SUPPRESS` for a child parser: it must not copy its own default over the
    value the parent already parsed (`ocrrag --json ask ...` has to stay JSON)."""
    return argparse.SUPPRESS if suppress else value


def add_common(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    """The flags that mean the same thing everywhere: spec, output mode, noise."""
    parser.add_argument(
        "--spec",
        type=Path,
        default=_default(suppress, None),
        metavar="PATH",
        help="pipeline spec (yaml); default: $OCRAG_SPEC or configs/pipeline/default.yaml",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        default=_default(suppress, False),
        help="machine-readable result on stdout",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        default=_default(suppress, False),
        help="no narration and no progress, only the result",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=_default(suppress, 0),
        help="more detail on stderr (repeatable)",
    )
    parser.add_argument(
        "--no-color",
        dest="no_color",
        action="store_true",
        default=_default(suppress, False),
        help="never use colour, even on a terminal",
    )


def add_sessions_root(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    parser.add_argument(
        "--sessions",
        type=Path,
        default=_default(suppress, None),
        metavar="DIR",
        help="journal root; default: $OCRAG_SESSIONS or data/sessions",
    )


def add_confirm(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        default=_default(suppress, False),
        help="do not ask before deleting anything",
    )


def add_filter(parser: argparse.ArgumentParser) -> None:
    """The retrieval filter both `search` and `ask` accept (ADR-0065)."""
    parser.add_argument(
        "--document",
        action="append",
        default=[],
        metavar="ID",
        help="restrict retrieval to this document id (repeatable)",
    )
    parser.add_argument(
        "--attr",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="restrict retrieval to documents tagged like this (repeatable)",
    )


def bounded(name: str, low: int, high: int) -> Callable[[str], int]:
    """argparse type with one message for both a bad number and a bad range."""

    def parse(value: str) -> int:
        try:
            number = int(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(f"{name} must be an integer") from exc
        if not low <= number <= high:
            raise argparse.ArgumentTypeError(f"{name} must be {low}..{high}")
        return number

    return parse


def add_window(parser: argparse.ArgumentParser, *, default_k: int | None) -> None:
    window = "pipeline config" if default_k is None else str(default_k)
    parser.add_argument(
        "--limit",
        "-k",
        dest="k",
        type=bounded("limit", MIN_SEARCH_K, MAX_SEARCH_K),
        default=default_k,
        metavar="N",
        help=(f"how many hits the step sees ({MIN_SEARCH_K}..{MAX_SEARCH_K}; default: {window})"),
    )
    parser.add_argument(
        "--candidates",
        type=bounded("candidates", MIN_SEARCH_K, MAX_SEARCH_CANDIDATES),
        default=None,
        metavar="N",
        help="widen the pool a reranker sees before cutting to --limit",
    )
    parser.add_argument(
        "--max-per-document",
        type=bounded("max_per_document", 1, MAX_SEARCH_K),
        default=None,
        metavar="N",
        help="keep at most N chunks from one document (default: no limit)",
    )


__all__ = [
    "add_common",
    "add_confirm",
    "add_filter",
    "add_sessions_root",
    "add_window",
    "bounded",
]
