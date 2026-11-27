"""`ocrrag` entry point: parse the flags, resolve the paths, run one command, report honestly.

A command module owns its flags and its rendering; this file owns the two things that must
be identical for every command: where the run looks (`config.resolve`) and what an exit
code means (`errors`). Nothing here knows about pipelines, documents or journals.

Exit codes (docs/CLI.md): `0` did what was asked, `1` the environment refused, `2` the
caller asked for something impossible, `130` interrupted.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version

import anyio
from ocrrag_core import Registry
from ocrrag_lib_pgstate import anyio_backend_options

from .commands import ask, doctor, documents, index, search, sessions, sources
from .config import Context, resolve
from .console import Console
from .errors import EXIT_INTERRUPTED, EXIT_OK, EXPECTED, classify
from .options import add_common

COMMANDS = (index, search, ask, documents, sources, sessions, doctor)

EPILOG = """examples:
  ocrrag index data/corpus --spec configs/pipeline/plain.yaml
  ocrrag ask "кто подписал акт" --spec configs/pipeline/plain.yaml --show-hits -v
  ocrrag search "штраф" --spec configs/pipeline/plain.yaml -k 5 --json
  ocrrag sessions list --query приказ
  ocrrag documents delete 3f2c --yes
  ocrrag doctor --spec configs/pipeline/plain.yaml
"""


def version() -> str:
    """The installed CLI version, or a plain marker when run from a checkout."""
    try:
        return package_version("ocrrag-cli")
    except PackageNotFoundError:
        return "0.0.0+source"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ocrrag",
        description="Ingest documents, ask questions and inspect a pipeline.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"ocrrag {version()}")
    add_common(parser)
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for module in COMMANDS:
        module.add_parser(subparsers)
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    registry: Registry | None = None,
    console: Console | None = None,
) -> int:
    """CLI entry point. `registry` and `console` are test seams; production uses the streams."""
    args = build_parser().parse_args(argv)
    screen = console if console is not None else _console(args)
    context = Context(
        settings=resolve(args.spec, getattr(args, "sessions", None)),
        console=screen,
        registry=registry,
    )
    try:
        # Windows needs a selector loop for the Postgres-backed stores.
        return anyio.run(args.run, context, args, backend_options=anyio_backend_options())
    except EXPECTED as exc:
        kind, code = classify(exc)
        screen.fail(kind, str(exc))
        return code
    except BrokenPipeError:
        # The reader went away (`| head`). Nothing to report and nothing to flush.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return EXIT_OK
    except KeyboardInterrupt:
        screen.fail("interrupted", "cancelled")
        return EXIT_INTERRUPTED


def _console(args: argparse.Namespace) -> Console:
    return Console(
        json_mode=args.as_json,
        jsonl=getattr(args, "jsonl", False),
        quiet=args.quiet,
        verbose=args.verbose,
        color=not args.no_color,
        assume_yes=getattr(args, "yes", False),
    )


__all__ = ["COMMANDS", "build_parser", "main", "version"]
