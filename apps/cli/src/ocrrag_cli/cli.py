"""`ocrrag` entry point: parse args, call a use case, render.

    ocrrag index data/corpus --spec configs/pipeline/default.yaml
    ocrrag ask "кто подписал акт" --spec configs/pipeline/agent.yaml --json
    ocrrag doctor --spec configs/pipeline/default.yaml

Only this layer writes to stdout. Exit codes: 0 ok, 1 runtime failure, 2 bad spec/usage.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

import anyio
from ocrrag_core import ConfigError, OcrRagError, Registry, StoreFilter
from ocrrag_services import PipelineInfo, PipelineService

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2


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
            "  ocrrag index data/corpus --spec configs/pipeline/default.yaml\n"
            '  ocrrag ask "кто подписал акт" --spec configs/pipeline/agent.yaml --json\n'
            "  ocrrag doctor --spec configs/pipeline/default.yaml"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)

    index = commands.add_parser("index", help="ingest files or directories")
    index.add_argument("paths", nargs="+", type=Path, help="files or directories to ingest")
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
    _common(ask)

    doctor = commands.add_parser("doctor", help="build the pipeline and print its identity")
    _common(doctor)
    return parser


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--spec", required=True, type=Path, help="pipeline spec (yaml)")
    parser.add_argument(
        "--json", dest="as_json", action="store_true", help="machine-readable output"
    )


async def _run(args: argparse.Namespace, registry: Registry | None) -> int:
    service = await PipelineService.open(args.spec, registry=registry)
    try:
        if args.command == "index":
            return await _index(service, args)
        if args.command == "ask":
            return await _ask(service, args)
        return _doctor(service, args)
    finally:
        await service.aclose()


async def _index(service: PipelineService, args: argparse.Namespace) -> int:
    reports = await service.ingest_paths(args.paths)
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
    flt = StoreFilter(document_ids=tuple(args.document)) if args.document else None
    answer = await service.ask(args.query, flt=flt)
    if args.as_json:
        _write_json(
            {
                "command": "ask",
                "namespace": service.namespace,
                "answer": answer.model_dump(mode="json"),
            }
        )
        return EXIT_OK
    sys.stdout.write(f"{answer.text}\n")
    if answer.citations:
        sys.stdout.write("\ncitations:\n")
        for number, citation in enumerate(answer.citations, 1):
            pages = f"p.{citation.page_from + 1}"
            if citation.page_to != citation.page_from:
                pages = f"p.{citation.page_from + 1}-{citation.page_to + 1}"
            sys.stdout.write(
                f"[{number}] {citation.document_id} {pages} ({citation.chunk_id})\n"
                f"    {citation.snippet}\n"
            )
    return EXIT_OK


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
    sys.stdout.write(f"pipeline: {info.pipeline_hash}\n")
    for stage in info.stages:
        sys.stdout.write(f"stage {stage.port}: {stage.plugin}\n")


def _write_json(payload: object) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
