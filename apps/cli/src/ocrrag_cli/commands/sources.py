"""`ocrrag sources`: what the connector sees, and what changed since the last ingest.

`scan` is read-only: it reports added/changed/missing entries and never ingests, so an
operator can look before a corpus refresh instead of discovering it afterwards.
"""

from __future__ import annotations

import argparse

from ocrrag_services import LOCAL_PRINCIPAL

from ..config import Context, pipeline
from ..errors import EXIT_OK
from ..options import add_common
from ..render import counted, scan_lines


def add_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser(
        "sources",
        help="the connector's corpus: list entries, scan for changes",
        description="Without an action: `sources list`.",
    )
    add_common(parser, suppress=True)
    parser.set_defaults(run=list_run, command="sources", action="list")
    actions = parser.add_subparsers(dest="action", metavar="ACTION")
    listing = actions.add_parser("list", help="every entry the connector discovers")
    add_common(listing, suppress=True)
    listing.set_defaults(run=list_run, command="sources", action="list")
    scan = actions.add_parser("scan", help="added, changed and missing entries (read-only)")
    add_common(scan, suppress=True)
    scan.set_defaults(run=scan_run, command="sources", action="scan")


async def list_run(ctx: Context, args: argparse.Namespace) -> int:
    async with pipeline(ctx) as service:
        view = await service.sources(LOCAL_PRINCIPAL)
        if ctx.console.json:
            ctx.console.emit(
                {"command": "sources", "action": "list", **view.model_dump(mode="json")}
            )
            return EXIT_OK
        for source in view.sources:
            name = source.title or source.uri
            ctx.console.line(
                f"{name}  {source.uri}  pages={source.pages} chunks={source.chunks}"
                + (f"  id={source.document_id}" if ctx.console.verbose else "")
            )
        if not view.sources:
            ctx.console.line("no sources")
        else:
            ctx.console.note(
                f"connector {view.connector or '-'} at {view.location or '-'}: "
                f"{counted(len(view.sources), 'entry')}"
            )
    return EXIT_OK


async def scan_run(ctx: Context, args: argparse.Namespace) -> int:
    async with pipeline(ctx) as service:
        report = await service.scan_sources(LOCAL_PRINCIPAL)
        if ctx.console.json:
            ctx.console.emit(
                {"command": "sources", "action": "scan", **report.model_dump(mode="json")}
            )
            return EXIT_OK
        for group in (report.added, report.changed, report.missing):
            for line in scan_lines(group):
                ctx.console.line(line)
        if report.unchanged:
            ctx.console.note(f"unchanged: {counted(len(report.unchanged), 'entry')}")
        if not (report.added or report.changed or report.missing):
            ctx.console.line("no changes")
    return EXIT_OK


__all__ = ["add_parser", "list_run", "scan_run"]
