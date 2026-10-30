"""`ocrrag` entry point: parse args, call a use case, render.

    ocrrag index --spec configs/pipeline/default.yaml          # connector corpus
    ocrrag index data/corpus --spec configs/pipeline/default.yaml
    ocrrag ask "кто подписал акт" --spec configs/pipeline/agent.yaml --json
    ocrrag ask "а штраф?" --spec configs/pipeline/agent.yaml --session s-1
    ocrrag search "штраф" --spec configs/pipeline/agent.yaml --limit 5 --json
    ocrrag sessions --json
    ocrrag doctor --spec configs/pipeline/default.yaml

Only this layer writes to stdout. Exit codes: 0 ok, 1 runtime failure, 2 bad spec/usage.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import anyio
from ocrrag_core import Answer, ConfigError, OcrRagError, Registry, StoreFilter
from ocrrag_services import (
    DEFAULT_SEARCH_K,
    DEFAULT_SESSIONS_ROOT,
    LOCAL_PRINCIPAL,
    MAX_SEARCH_CANDIDATES,
    MAX_SEARCH_K,
    MIN_SEARCH_K,
    ChatService,
    PipelineInfo,
    PipelineService,
    SessionInfo,
    list_sessions,
)

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2

# Same window as `Answer` citations in the core (`_finalize`): a reader should not see a
# different snippet length depending on whether they asked or searched.
SNIPPET_CHARS = 280


def main(argv: Sequence[str] | None = None, *, registry: Registry | None = None) -> int:
    """CLI entry point. `registry` is a test seam; production always loads entry points."""
    args = _parser().parse_args(argv)
    try:
        return anyio.run(_run, args, registry)
    except ConfigError as exc:
        sys.stderr.write(f"ocrrag: {exc}\n")
        return EXIT_USAGE
    except OcrRagError as exc:
        sys.stderr.write(f"ocrrag: {exc}\n")
        return EXIT_FAILURE


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ocrrag",
        description="Ingest documents, ask questions and inspect a pipeline.",
        epilog=(
            "examples:\n"
            "  ocrrag index --spec configs/pipeline/default.yaml  # connector corpus\n"
            "  ocrrag index data/corpus --spec configs/pipeline/default.yaml\n"
            '  ocrrag ask "кто подписал акт" --spec configs/pipeline/agent.yaml --json\n'
            "  ocrrag doctor --spec configs/pipeline/default.yaml"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)

    index = commands.add_parser(
        "index",
        help="ingest files and directories, or the connector's whole corpus",
        description=(
            "With paths: ingest exactly those files and directories. "
            "Without paths: ingest everything the pipeline's connector discovers."
        ),
    )
    index.add_argument(
        "paths",
        nargs="*",
        type=Path,
        help="files or directories to ingest; omit to use the connector's corpus",
    )
    _common(index)

    ask = commands.add_parser("ask", help="answer a question and show citations")
    ask.add_argument("query", help="question in natural language")
    ask.add_argument(
        "--document",
        action="append",
        default=[],
        metavar="ID",
        help="restrict retrieval to this document id (repeatable)",
    )
    ask.add_argument(
        "--limit",
        "-k",
        dest="k",
        type=_int_between("limit", MIN_SEARCH_K, MAX_SEARCH_K),
        default=None,
        metavar="N",
        help="how many hits the answerer sees "
        f"({MIN_SEARCH_K}..{MAX_SEARCH_K}; default: pipeline config)",
    )
    ask.add_argument(
        "--candidates",
        type=_int_between("candidates", MIN_SEARCH_K, MAX_SEARCH_CANDIDATES),
        default=None,
        metavar="N",
        help="widen the pool a reranker sees before cutting to --limit",
    )
    ask.add_argument(
        "--session",
        metavar="ID",
        help="continue this journal instead of a stateless answer",
    )
    ask.add_argument(
        "--sessions",
        type=Path,
        default=DEFAULT_SESSIONS_ROOT,
        metavar="DIR",
        help="session journal root (default: data/sessions)",
    )
    _common(ask)

    search = commands.add_parser(
        "search",
        help="show ranked chunks without an answerer",
        description="Retrieval only: embed, search, optional rerank. Same pipeline as `ask`.",
    )
    search.add_argument("query", help="query in natural language")
    search.add_argument(
        "--document",
        action="append",
        default=[],
        metavar="ID",
        help="restrict retrieval to this document id (repeatable)",
    )
    search.add_argument(
        "--limit",
        "-k",
        dest="k",
        type=_int_between("limit", MIN_SEARCH_K, MAX_SEARCH_K),
        default=DEFAULT_SEARCH_K,
        metavar="N",
        help=f"how many hits to return, {MIN_SEARCH_K}..{MAX_SEARCH_K} "
        f"(default: {DEFAULT_SEARCH_K})",
    )
    search.add_argument(
        "--candidates",
        type=_int_between("candidates", MIN_SEARCH_K, MAX_SEARCH_CANDIDATES),
        default=None,
        metavar="N",
        help="widen the pool a reranker sees before cutting to --limit",
    )
    search.add_argument(
        "--max-per-document",
        type=_int_between("max_per_document", 1, MAX_SEARCH_K),
        default=None,
        metavar="N",
        help="keep at most N chunks from one document (default: no limit)",
    )
    _common(search)

    sessions = commands.add_parser("sessions", help="list recorded sessions")
    sessions.add_argument(
        "--sessions",
        type=Path,
        default=DEFAULT_SESSIONS_ROOT,
        metavar="DIR",
        help="session journal root (default: data/sessions)",
    )
    sessions.add_argument(
        "--json", dest="as_json", action="store_true", help="machine-readable output"
    )

    doctor = commands.add_parser("doctor", help="build the pipeline and print its identity")
    _common(doctor)
    return parser


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--spec", required=True, type=Path, help="pipeline spec (yaml)")
    parser.add_argument(
        "--json", dest="as_json", action="store_true", help="machine-readable output"
    )


def _int_between(name: str, low: int, high: int) -> Callable[[str], int]:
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


async def _run(args: argparse.Namespace, registry: Registry | None) -> int:
    if args.command == "sessions":
        return await _list_sessions(args)
    if args.command == "ask" and args.session:
        async with await ChatService.open(
            args.spec,
            sessions_root=args.sessions,
            registry=registry,
        ) as chat:
            answer = await chat.ask(LOCAL_PRINCIPAL, args.session, args.query, flt=_filter(args))
            return _emit_answer(chat.namespace, answer, args.as_json, session=args.session)
    service = await PipelineService.open(args.spec, registry=registry)
    try:
        if args.command == "index":
            return await _index(service, args)
        if args.command == "ask":
            return await _ask(service, args)
        if args.command == "search":
            return await _search(service, args)
        return _doctor(service, args)
    finally:
        await service.aclose()


async def _index(service: PipelineService, args: argparse.Namespace) -> int:
    reports = (
        await service.ingest_paths(LOCAL_PRINCIPAL, args.paths)
        if args.paths
        else await service.ingest_corpus(LOCAL_PRINCIPAL)
    )
    if args.as_json:
        _write_json(
            {
                "command": "index",
                "namespace": service.namespace,
                "documents": [report.model_dump(mode="json") for report in reports],
            }
        )
        return EXIT_OK
    for report in reports:
        sys.stdout.write(
            f"indexed {report.source} -> {report.document_id} "
            f"(pages={report.pages}, chunks={report.chunks})\n"
        )
    sys.stdout.write(f"namespace: {service.namespace}\n")
    return EXIT_OK


async def _ask(service: PipelineService, args: argparse.Namespace) -> int:
    answer = await service.ask(
        LOCAL_PRINCIPAL,
        args.query,
        k=args.k,
        candidates=args.candidates,
        flt=_filter(args),
    )
    return _emit_answer(service.namespace, answer, args.as_json)


async def _search(service: PipelineService, args: argparse.Namespace) -> int:
    hits = await service.search(
        LOCAL_PRINCIPAL,
        args.query,
        k=args.k,
        candidates=args.candidates,
        max_per_document=args.max_per_document,
        flt=_filter(args),
    )
    if args.as_json:
        _write_json(
            {
                "command": "search",
                "namespace": service.namespace,
                "hits": [hit.model_dump(mode="json") for hit in hits],
            }
        )
        return EXIT_OK
    if not hits:
        sys.stdout.write("no hits\n")
        return EXIT_OK
    for number, hit in enumerate(hits, 1):
        pages = _pages(hit.page_from, hit.page_to)
        sys.stdout.write(
            f"[{number}] {hit.document_id} {pages} ({hit.chunk_id}) "
            f"score={hit.score:.4f} kind={hit.score_kind}\n"
            f"    {hit.text[:SNIPPET_CHARS]}\n"
        )
    return EXIT_OK


def _filter(args: argparse.Namespace) -> StoreFilter | None:
    return StoreFilter(document_ids=tuple(args.document)) if args.document else None


def _pages(page_from: int, page_to: int) -> str:
    """1-based human pagination; the IR keeps zero-based page indexes."""
    if page_to == page_from:
        return f"p.{page_from + 1}"
    return f"p.{page_from + 1}-{page_to + 1}"


def _emit_answer(
    namespace: str,
    answer: Answer,
    as_json: bool,
    *,
    session: str | None = None,
) -> int:
    if as_json:
        payload: dict[str, object] = {
            "command": "ask",
            "namespace": namespace,
            "answer": answer.model_dump(mode="json"),
        }
        if session is not None:
            payload["session"] = session
        _write_json(payload)
        return EXIT_OK
    if session is not None:
        sys.stdout.write(f"session: {session}\n")
    sys.stdout.write(f"{answer.text}\n")
    if answer.citations:
        sys.stdout.write("\ncitations:\n")
        for number, citation in enumerate(answer.citations, 1):
            pages = _pages(citation.page_from, citation.page_to)
            sys.stdout.write(
                f"[{number}] {citation.document_id} {pages} ({citation.chunk_id})\n"
                f"    {citation.snippet}\n"
            )
    return EXIT_OK


async def _list_sessions(args: argparse.Namespace) -> int:
    entries = await list_sessions(LOCAL_PRINCIPAL, args.sessions)
    if args.as_json:
        _write_json(
            {
                "command": "sessions",
                "sessions": [entry.model_dump(mode="json") for entry in entries],
            }
        )
        return EXIT_OK
    _write_sessions(entries)
    return EXIT_OK


def _write_sessions(entries: tuple[SessionInfo, ...]) -> None:
    if not entries:
        sys.stdout.write("no sessions\n")
        return
    for entry in entries:
        title = entry.title or "-"
        sys.stdout.write(f"{entry.started_at}  {entry.session_id}  {title}  ({entry.namespace})\n")


def _doctor(service: PipelineService, args: argparse.Namespace) -> int:
    info = service.describe()
    if args.as_json:
        _write_json({"command": "doctor", **info.model_dump(mode="json")})
        return EXIT_OK
    _write_info(info)
    return EXIT_OK


def _write_info(info: PipelineInfo) -> None:
    sys.stdout.write(f"corpus: {info.corpus} v{info.corpus_version}\n")
    sys.stdout.write(f"namespace: {info.namespace}\n")
    sys.stdout.write(f"index: {info.index_hash}\n")
    sys.stdout.write(f"pipeline: {info.pipeline_hash}\n")
    for stage in info.stages:
        sys.stdout.write(f"stage {stage.port}: {stage.plugin}\n")


def _write_json(payload: object) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
