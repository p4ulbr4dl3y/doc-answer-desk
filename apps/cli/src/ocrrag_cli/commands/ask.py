"""`ocrrag ask`: one question, one answer, live.

Everything a reader needs to judge an answer is here: the text as it is written, the
fragments the answerer found (`--show-hits`), the steps it took (`--show-steps`), whether
it refused or was cut off, and the pipeline identity (`-v`). `--jsonl` is the same turn as
an event stream, matching the HTTP transport; `--json` is the final object only.
"""

from __future__ import annotations

import argparse
import time

from ocrrag_core import Answer, ConfigError
from ocrrag_services import LOCAL_PRINCIPAL

from ..config import Context, chat, pipeline
from ..errors import EXIT_OK
from ..options import add_common, add_filter, add_sessions_root, add_window
from ..render import answer_lines, citation_lines, footer_lines, verdict_lines
from ..stream import TurnPrinter
from .common import store_filter


def add_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser("ask", help="answer a question and show citations")
    parser.add_argument("query", help="question in natural language")
    parser.add_argument(
        "--session",
        metavar="ID",
        help="continue this journal instead of a stateless answer",
    )
    add_sessions_root(parser)
    add_filter(parser)
    add_window(parser, default_k=None)
    parser.add_argument(
        "--show-steps",
        action="store_true",
        help="print the answerer's steps on stderr as they happen",
    )
    parser.add_argument(
        "--show-hits",
        action="store_true",
        help="print the fragments each step found, on stderr",
    )
    parser.add_argument(
        "--no-stream",
        action="store_true",
        help="wait for the whole answer instead of printing it as it is written",
    )
    parser.add_argument(
        "--jsonl",
        action="store_true",
        help="stream the turn as JSON lines (step/hits/delta/answer)",
    )
    add_common(parser, suppress=True)
    parser.set_defaults(run=run, command="ask")


async def run(ctx: Context, args: argparse.Namespace) -> int:
    console = ctx.console
    if args.as_json and args.jsonl:
        raise ConfigError("--json and --jsonl are two shapes of one stream: pass one")
    verbose = console.verbose > 0
    printer = TurnPrinter(
        console,
        show_steps=args.show_steps or verbose,
        show_hits=args.show_hits or verbose,
        stream_text=not args.no_stream and not console.machine,
    )
    sink = None if console.json else printer.sink
    flt = store_filter(args)
    started = time.monotonic()
    if args.session:
        async with chat(ctx) as service:
            answer = await service.ask(
                LOCAL_PRINCIPAL,
                args.session,
                args.query,
                k=args.k,
                candidates=args.candidates,
                max_per_document=args.max_per_document,
                flt=flt,
                progress=sink,
            )
            namespace, identity = service.namespace, service.pipeline_hash
    else:
        async with pipeline(ctx) as service:
            answer = await service.ask(
                LOCAL_PRINCIPAL,
                args.query,
                k=args.k,
                candidates=args.candidates,
                max_per_document=args.max_per_document,
                flt=flt,
                progress=sink,
            )
            namespace, identity = service.namespace, service.pipeline_hash

    elapsed = time.monotonic() - started
    _emit(ctx, args, answer, namespace, identity, printer, elapsed)
    return EXIT_OK


def _emit(
    ctx: Context,
    args: argparse.Namespace,
    answer: Answer,
    namespace: str,
    identity: str,
    printer: TurnPrinter,
    elapsed: float,
) -> None:
    console = ctx.console
    printer.finish()
    payload: dict[str, object] = {
        "command": "ask",
        "namespace": namespace,
        "answer": answer.model_dump(mode="json"),
        "elapsed_ms": round(elapsed * 1000),
    }
    if args.session:
        payload["session"] = args.session
    if console.json:
        console.emit(payload)
        return
    if console.jsonl:
        console.event("answer", payload)
        return
    if args.session:
        console.line(f"session: {args.session}")
    if printer.streamed:
        if answer.citations:
            console.line("")
            console.line("citations:")
            for number, citation in enumerate(answer.citations, 1):
                for line in citation_lines(number, citation):
                    console.line(line)
    else:
        for line in answer_lines(answer):
            console.line(line)
    for line in verdict_lines(answer):
        console.line(console.yellow(line))
    for line in footer_lines(
        pipeline_hash=identity,
        k=args.k,
        seconds=elapsed,
        citations=len(answer.citations),
        steps=printer.steps,
    ):
        console.detail(console.dim(line))


__all__ = ["add_parser", "run"]
