"""`ocrrag sessions`: the recorded dialogue, without a pipeline.

Reading, renaming and deleting a journal needs no spec (ADR-0026), so these commands work
on a machine where the plugins cannot be imported - which is exactly when you want to look
at what was asked. `ask --session` is the only journal command that needs an answerer.
"""

from __future__ import annotations

import argparse

from ocrrag_services import (
    DEFAULT_PAGE_SIZE,
    LOCAL_PRINCIPAL,
    MAX_PAGE_SIZE,
    delete_session,
    page_sessions,
    read_session,
    rename_session,
)

from ..config import Context
from ..errors import EXIT_OK, confirm
from ..options import add_common, add_confirm, add_sessions_root, bounded
from ..render import counted, session_detail, session_row


def add_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser(
        "sessions",
        help="list, read, rename or remove recorded dialogues",
        description="Without an action: `sessions list`.",
    )
    add_sessions_root(parser)
    _add_page(parser)
    parser.add_argument("--query", metavar="TEXT", default=None, help="filter by the printed name")
    add_common(parser, suppress=True)
    parser.set_defaults(run=list_run, command="sessions", action="list")
    actions = parser.add_subparsers(dest="action", metavar="ACTION")

    listing = actions.add_parser("list", help="every visible dialogue, newest first")
    add_sessions_root(listing, suppress=True)
    _add_page(listing, suppress=True)
    listing.add_argument(
        "--query", metavar="TEXT", default=argparse.SUPPRESS, help="filter by the printed name"
    )
    add_common(listing, suppress=True)
    listing.set_defaults(run=list_run, command="sessions", action="list")

    show = actions.add_parser("show", help="one dialogue as a transcript")
    show.add_argument("session_id", metavar="ID")
    show.add_argument("--limit", type=bounded("limit", 1, MAX_PAGE_SIZE), default=DEFAULT_PAGE_SIZE)
    show.add_argument("--before", type=int, default=None, metavar="SEQ", help="older messages")
    add_sessions_root(show, suppress=True)
    add_common(show, suppress=True)
    show.set_defaults(run=show_run, command="sessions", action="show")

    rename = actions.add_parser("rename", help="give a dialogue the name you will look for")
    rename.add_argument("session_id", metavar="ID")
    rename.add_argument("title", metavar="TITLE")
    add_sessions_root(rename, suppress=True)
    add_common(rename, suppress=True)
    rename.set_defaults(run=rename_run, command="sessions", action="rename")

    remove = actions.add_parser("rm", help="delete dialogues and their journals")
    remove.add_argument("session_id", nargs="+", metavar="ID")
    add_sessions_root(remove, suppress=True)
    add_confirm(remove)
    add_common(remove, suppress=True)
    remove.set_defaults(run=rm_run, command="sessions", action="rm")


def _add_page(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    parser.add_argument(
        "--limit",
        type=bounded("limit", 1, MAX_PAGE_SIZE),
        default=argparse.SUPPRESS if suppress else DEFAULT_PAGE_SIZE,
    )
    parser.add_argument(
        "--before",
        metavar="ID",
        default=argparse.SUPPRESS if suppress else None,
        help="cursor: the last id of the previous page",
    )


async def list_run(ctx: Context, args: argparse.Namespace) -> int:
    page = await page_sessions(
        LOCAL_PRINCIPAL,
        ctx.settings.sessions,
        limit=args.limit,
        before=args.before,
        q=args.query,
    )
    if ctx.console.json:
        ctx.console.emit(
            {
                "command": "sessions",
                "action": "list",
                "sessions": [entry.model_dump(mode="json") for entry in page.sessions],
                "next_before": page.next_before,
            }
        )
        return EXIT_OK
    for entry in page.sessions:
        ctx.console.line(session_row(entry))
    if not page.sessions:
        ctx.console.line("no sessions")
    elif page.next_before:
        ctx.console.note(f"next: --before {page.next_before}")
    return EXIT_OK


async def show_run(ctx: Context, args: argparse.Namespace) -> int:
    detail = await read_session(
        LOCAL_PRINCIPAL,
        args.session_id,
        ctx.settings.sessions,
        limit=args.limit,
        before=args.before,
    )
    if ctx.console.json:
        ctx.console.emit(
            {"command": "sessions", "action": "show", **detail.model_dump(mode="json")}
        )
        return EXIT_OK
    for line in session_detail(detail, verbose=ctx.console.verbose > 0):
        ctx.console.line(line)
    if detail.next_before is not None:
        ctx.console.note(f"older messages: --before {detail.next_before}")
    return EXIT_OK


async def rename_run(ctx: Context, args: argparse.Namespace) -> int:
    entry = await rename_session(
        LOCAL_PRINCIPAL, args.session_id, args.title, ctx.settings.sessions
    )
    if ctx.console.json:
        ctx.console.emit(
            {"command": "sessions", "action": "rename", "session": entry.model_dump(mode="json")}
        )
        return EXIT_OK
    ctx.console.line(f"renamed {entry.session_id} -> {entry.title}")
    return EXIT_OK


async def rm_run(ctx: Context, args: argparse.Namespace) -> int:
    ids: list[str] = args.session_id
    confirm(
        ctx.console,
        f"delete {counted(len(ids), 'dialogue')} ({', '.join(ids)})?",
        yes=args.yes,
    )
    for session_id in ids:
        await delete_session(LOCAL_PRINCIPAL, session_id, ctx.settings.sessions)
        if not ctx.console.json:
            ctx.console.line(f"deleted {session_id}")
    if ctx.console.json:
        ctx.console.emit({"command": "sessions", "action": "rm", "deleted": ids})
    return EXIT_OK


__all__ = ["add_parser", "list_run", "rename_run", "rm_run", "show_run"]
