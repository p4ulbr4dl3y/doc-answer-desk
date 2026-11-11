"""`ocrrag documents`: what is in the index, and the three ways to change it.

An operator's view of the corpus: list and read without opening a browser, reindex or
reread after a parser fix, rename and tag, and delete - which asks first. Every command
here exists because the alternative was "open the web app", and a terminal tool that sends
you to a browser for the last step is not a terminal tool.
"""

from __future__ import annotations

import argparse

from ocrrag_core import ConfigError
from ocrrag_services import (
    DEFAULT_PAGE_SIZE,
    LOCAL_PRINCIPAL,
    MAX_DOCUMENT_TITLE_CHARS,
    MAX_PAGE_SIZE,
    DocumentChunks,
    DocumentInfo,
    DocumentPages,
    parse_attr_pair,
)

from ..config import Context, pipeline
from ..errors import EXIT_OK, confirm
from ..options import add_common, add_confirm, bounded
from ..render import counted, document_detail, document_row, pages


def add_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser(
        "documents",
        help="list, inspect, retag or remove indexed documents",
        description="Without an action: `documents list`.",
    )
    add_common(parser, suppress=True)
    _add_listing(parser)
    parser.set_defaults(run=list_run, command="documents", action="list")

    actions = parser.add_subparsers(dest="action", metavar="ACTION")

    listing = actions.add_parser("list", help="the corpus, newest metadata first")
    add_common(listing, suppress=True)
    _add_listing(listing, suppress=True)
    listing.set_defaults(run=list_run, command="documents", action="list")

    show = actions.add_parser("show", help="metadata and pages of one document")
    show.add_argument("document_id", metavar="ID")
    add_common(show, suppress=True)
    show.set_defaults(run=show_run, command="documents", action="show")

    chunks = actions.add_parser("chunks", help="the chunks behind the search results")
    chunks.add_argument("document_id", metavar="ID")
    chunks.add_argument("--from-page", type=int, default=None, metavar="N")
    chunks.add_argument("--to-page", type=int, default=None, metavar="N")
    add_common(chunks, suppress=True)
    chunks.set_defaults(run=chunks_run, command="documents", action="chunks")

    reader = actions.add_parser("pages", help="the canonical pages of one document")
    reader.add_argument("document_id", metavar="ID")
    reader.add_argument("--from-page", type=int, default=None, metavar="N")
    reader.add_argument("--to-page", type=int, default=None, metavar="N")
    add_common(reader, suppress=True)
    reader.set_defaults(run=pages_run, command="documents", action="pages")

    delete = actions.add_parser("delete", help="remove documents and their derived data")
    delete.add_argument("document_id", nargs="+", metavar="ID")
    add_confirm(delete)
    add_common(delete, suppress=True)
    delete.set_defaults(run=delete_run, command="documents", action="delete")

    reindex = actions.add_parser("reindex", help="rebuild chunks and vectors for one document")
    reindex.add_argument("document_id", metavar="ID")
    add_common(reindex, suppress=True)
    reindex.set_defaults(run=reindex_run, command="documents", action="reindex")

    reread = actions.add_parser("reread", help="run OCR again for a document or one page")
    reread.add_argument("document_id", metavar="ID")
    reread.add_argument("--page", type=int, default=None, metavar="N", help="0-based page index")
    add_common(reread, suppress=True)
    reread.set_defaults(run=reread_run, command="documents", action="reread")

    meta = actions.add_parser("meta", help="rename a document or change its tags")
    meta.add_argument("document_id", metavar="ID")
    meta.add_argument(
        "--title",
        default=None,
        metavar="TEXT",
        help=f"at most {MAX_DOCUMENT_TITLE_CHARS} characters",
    )
    meta.add_argument(
        "--attr",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="set or replace a tag (repeatable)",
    )
    meta.add_argument(
        "--unset", action="append", default=[], metavar="KEY", help="remove a tag (repeatable)"
    )
    add_common(meta, suppress=True)
    meta.set_defaults(run=meta_run, command="documents", action="meta")


def _add_listing(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    """The list flags, declared on `documents` and on `documents list` alike."""
    keep = argparse.SUPPRESS if suppress else None
    parser.add_argument(
        "--limit",
        type=bounded("limit", 1, MAX_PAGE_SIZE),
        default=argparse.SUPPRESS if suppress else DEFAULT_PAGE_SIZE,
    )
    parser.add_argument(
        "--after", metavar="ID", default=keep, help="cursor: the last id of the previous page"
    )
    parser.add_argument(
        "--query", metavar="TEXT", default=keep, help="filter by the name the list prints"
    )
    parser.add_argument(
        "--sort",
        choices=("id", "title", "pages", "chunks", "added"),
        default=argparse.SUPPRESS if suppress else "id",
        help="order of the page (default: id; added = newest first)",
    )
    parser.add_argument(
        "--origin",
        action="append",
        default=argparse.SUPPRESS if suppress else [],
        metavar="KIND",
        help="filter by origin (repeatable)",
    )
    parser.add_argument(
        "--attr",
        action="append",
        default=argparse.SUPPRESS if suppress else [],
        metavar="KEY=VALUE",
        help="filter by tag (repeatable)",
    )


async def list_run(ctx: Context, args: argparse.Namespace) -> int:
    attrs = tuple(parse_attr_pair(raw) for raw in args.attr)
    async with pipeline(ctx) as service:
        page = await service.document_page(
            LOCAL_PRINCIPAL,
            limit=args.limit,
            after=args.after,
            q=args.query,
            sort=args.sort,
            origins=tuple(args.origin),
            attrs=attrs,
        )
        if ctx.console.json:
            ctx.console.emit(
                {"command": "documents", "action": "list", **page.model_dump(mode="json")}
            )
            return EXIT_OK
        for document in page.documents:
            ctx.console.line(document_row(document, verbose=ctx.console.verbose > 0))
        if not page.documents:
            ctx.console.line("no documents")
        else:
            ctx.console.note(
                f"{counted(page.total, 'document')}"
                + (f", next: --after {page.next_after}" if page.next_after else "")
            )
    return EXIT_OK


async def show_run(ctx: Context, args: argparse.Namespace) -> int:
    async with pipeline(ctx) as service:
        view = await service.document_pages(LOCAL_PRINCIPAL, args.document_id)
        if ctx.console.json:
            ctx.console.emit(
                {"command": "documents", "action": "show", **view.model_dump(mode="json")}
            )
            return EXIT_OK
        for line in document_detail(view):
            ctx.console.line(line)
        if view.page_count and not view.pages:
            ctx.console.detail("pages are stored on demand; `documents pages ID` reads them")
        for page in view.pages:
            ctx.console.detail(
                f"  p.{page.index + 1}  {page.width}x{page.height}  blocks={len(page.blocks)}"
            )
    return EXIT_OK


async def chunks_run(ctx: Context, args: argparse.Namespace) -> int:
    async with pipeline(ctx) as service:
        view: DocumentChunks = await service.document_chunks(
            LOCAL_PRINCIPAL,
            args.document_id,
            page_from=args.from_page,
            page_to=args.to_page,
        )
        if ctx.console.json:
            ctx.console.emit(
                {"command": "documents", "action": "chunks", **view.model_dump(mode="json")}
            )
            return EXIT_OK
        for chunk in view.chunks:
            ctx.console.line(
                f"[{chunk.chunk_id}] {pages(chunk.page_from, chunk.page_to)}  {chunk.text}"
            )
        if not view.chunks:
            ctx.console.line("no chunks")
        else:
            ctx.console.note(counted(len(view.chunks), "chunk"))
    return EXIT_OK


async def pages_run(ctx: Context, args: argparse.Namespace) -> int:
    async with pipeline(ctx) as service:
        view: DocumentPages = await service.document_pages(
            LOCAL_PRINCIPAL,
            args.document_id,
            page_from=args.from_page,
            page_to=args.to_page,
        )
        if ctx.console.json:
            ctx.console.emit(
                {"command": "documents", "action": "pages", **view.model_dump(mode="json")}
            )
            return EXIT_OK
        if not view.pages:
            ctx.console.line("no pages")
            return EXIT_OK
        for page in view.pages:
            ctx.console.line(f"p.{page.index + 1}")
            for block in page.blocks:
                text = block.text.strip()
                if text:
                    ctx.console.line(f"  {text}")
        ctx.console.note(counted(len(view.pages), "page"))
    return EXIT_OK


async def delete_run(ctx: Context, args: argparse.Namespace) -> int:
    ids: list[str] = args.document_id
    confirm(
        ctx.console,
        f"delete {counted(len(ids), 'document')} ({', '.join(ids)}) and their derived data?",
        yes=args.yes,
    )
    reports: list[dict[str, object]] = []
    async with pipeline(ctx) as service:
        for document_id in ids:
            report = await service.delete_document(LOCAL_PRINCIPAL, document_id)
            reports.append(report.model_dump(mode="json"))
            if not ctx.console.json:
                chunks = counted(report.chunks, "chunk")
                ctx.console.line(f"deleted {report.document_id} ({chunks})")
    if ctx.console.json:
        ctx.console.emit({"command": "documents", "action": "delete", "deleted": reports})
    return EXIT_OK


async def reindex_run(ctx: Context, args: argparse.Namespace) -> int:
    async with pipeline(ctx) as service:
        report = await service.reindex_document(LOCAL_PRINCIPAL, args.document_id)
        if ctx.console.json:
            ctx.console.emit(
                {"command": "documents", "action": "reindex", **report.model_dump(mode="json")}
            )
            return EXIT_OK
        ctx.console.line(f"reindexed {report.document_id} ({counted(report.chunks, 'chunk')})")
    return EXIT_OK


async def reread_run(ctx: Context, args: argparse.Namespace) -> int:
    async with pipeline(ctx) as service:
        if args.page is not None:
            page = await service.reread_page(LOCAL_PRINCIPAL, args.document_id, args.page)
            if ctx.console.json:
                ctx.console.emit(
                    {"command": "documents", "action": "reread", **page.model_dump(mode="json")}
                )
                return EXIT_OK
            ctx.console.line(
                f"reread {page.document_id} p.{page.index + 1} "
                f"(blocks={len(page.blocks)}, "
                f"{counted(page.chunks, 'chunk')})"
            )
            return EXIT_OK
        report = await service.reread_document(
            LOCAL_PRINCIPAL,
            args.document_id,
            progress=lambda event: ctx.console.status(f"{event.stage}"),
        )
        ctx.console.clear_status()
        if ctx.console.json:
            ctx.console.emit(
                {"command": "documents", "action": "reread", **report.model_dump(mode="json")}
            )
            return EXIT_OK
        ctx.console.line(
            f"reread {report.source} -> {report.document_id} "
            f"(pages={report.pages}, chunks={report.chunks})"
        )
    return EXIT_OK


async def meta_run(ctx: Context, args: argparse.Namespace) -> int:
    attrs = dict(parse_attr_pair(raw) for raw in args.attr)
    for key in args.unset:
        attrs[key.strip()] = ""
    if args.title is None and not attrs:
        raise ConfigError("nothing to change: pass --title, --attr or --unset")
    async with pipeline(ctx) as service:
        document: DocumentInfo = await service.update_document_meta(
            LOCAL_PRINCIPAL, args.document_id, title=args.title, attrs=attrs or None
        )
        if ctx.console.json:
            ctx.console.emit(
                {"command": "documents", "action": "meta", **document.model_dump(mode="json")}
            )
            return EXIT_OK
        ctx.console.line(document_row(document, verbose=True))
    return EXIT_OK


__all__ = [
    "add_parser",
    "chunks_run",
    "delete_run",
    "list_run",
    "meta_run",
    "pages_run",
    "reindex_run",
    "reread_run",
    "show_run",
]
