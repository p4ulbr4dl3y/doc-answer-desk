"""`ocrrag search`: ranked fragments, no answerer.

The row quotes the window the server computed (ADR-0048) and names the document the way a
person saved it. Search is read-only, so it never needs `--yes` and never writes a journal.
"""

from __future__ import annotations

import argparse

from ocrrag_services import DEFAULT_SEARCH_K, LOCAL_PRINCIPAL, MAX_SEARCH_K

from ..config import Context, pipeline
from ..errors import EXIT_OK
from ..options import add_common, add_filter, add_window
from ..render import hit_lines
from .common import store_filter


def add_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser(
        "search",
        help="show ranked chunks without an answerer",
        description="Retrieval only: embed, search, optional rerank. Same pipeline as `ask`.",
    )
    parser.add_argument("query", help="query in natural language")
    add_filter(parser)
    add_window(parser, default_k=DEFAULT_SEARCH_K)
    add_common(parser, suppress=True)
    parser.set_defaults(run=run, command="search")


async def run(ctx: Context, args: argparse.Namespace) -> int:
    console = ctx.console
    async with pipeline(ctx) as service:
        found = await service.search_result(
            LOCAL_PRINCIPAL,
            args.query,
            k=args.k,
            candidates=args.candidates,
            max_per_document=args.max_per_document,
            flt=store_filter(args),
        )
        hits = found.hits
        if console.json:
            console.emit(
                {
                    "command": "search",
                    "namespace": service.namespace,
                    "hits": [hit.model_dump(mode="json") for hit in hits],
                    # The window is what was asked for; `total` is what the pool held. A
                    # script that reads only `hits` cannot tell a complete list from a cut
                    # one, and it is the number it would have to re-run a wider window to
                    # get back.
                    "total": found.total,
                    "pool": found.pool,
                }
            )
        elif not hits:
            console.line("no hits")
        else:
            for number, hit in enumerate(hits, 1):
                for line in hit_lines(number, hit):
                    console.line(line)
            # The count is printed only when the list is short of it: a footer that says
            # "10 of 10" on every search is furniture.
            if found.total > len(hits):
                console.line(
                    f"shown {len(hits)} of {found.total} - "
                    f"raise --k (at most {MAX_SEARCH_K}) to see more"
                )
    return EXIT_OK


__all__ = ["add_parser", "run"]
