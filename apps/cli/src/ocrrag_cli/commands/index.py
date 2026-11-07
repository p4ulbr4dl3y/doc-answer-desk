"""`ocrrag index`: put documents into the store, one line per file.

The batch loop lives in the adapter on purpose: per-item progress and "keep going after a
failure" are properties of a terminal run, and the single-file use cases already accept a
progress sink. The order and the bounds come from `services.expand_paths`, so the CLI does
not re-invent which files a directory means.
"""

from __future__ import annotations

import argparse
from collections.abc import Awaitable, Callable
from pathlib import Path

import anyio
from ocrrag_core import ConfigError, IngestEvent
from ocrrag_services import LOCAL_PRINCIPAL, IngestReport, PipelineService, expand_paths

from ..config import Context, pipeline
from ..errors import EXIT_FAILURE, EXIT_OK, EXPECTED
from ..options import add_common
from ..render import counted

Sink = Callable[[IngestEvent], None]
Job = Callable[[Sink], Awaitable[IngestReport]]


def add_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser(
        "index",
        help="ingest files, directories or the connector's corpus",
        description=(
            "With paths: ingest exactly those files and directories. With --source: ingest "
            "those connector entries. With neither: ingest everything the connector discovers."
        ),
    )
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        help="files or directories to ingest; omit to use the connector's corpus",
    )
    parser.add_argument(
        "--source",
        action="append",
        default=[],
        metavar="URI",
        help="connector entry to ingest (repeatable); do not mix with paths",
    )
    stop = parser.add_mutually_exclusive_group()
    stop.add_argument(
        "--fail-fast",
        action="store_true",
        help="stop at the first document that fails instead of finishing the batch",
    )
    stop.add_argument(
        "--keep-going",
        action="store_true",
        help="finish the batch after a failure (the default; kept for symmetry)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="list what would be ingested and touch nothing",
    )
    add_common(parser, suppress=True)
    parser.set_defaults(run=run, command="index")


async def run(ctx: Context, args: argparse.Namespace) -> int:
    if args.paths and args.source:
        raise ConfigError("pass paths or --source, not both")
    async with pipeline(ctx) as service:
        jobs = await _jobs(service, args)
        if args.dry_run:
            return _dry_run(ctx, service, jobs)
        return await _ingest(ctx, service, jobs, fail_fast=args.fail_fast)


async def _jobs(service: PipelineService, args: argparse.Namespace) -> list[tuple[str, Job]]:
    """The batch in the order the services would have taken it."""
    if args.paths:
        files = await anyio.to_thread.run_sync(expand_paths, tuple(args.paths))
        return [(str(path), _file_job(service, path)) for path in files]
    if args.source:
        return [(uri, _source_job(service, uri)) for uri in args.source]
    view = await service.sources(LOCAL_PRINCIPAL)
    if not view.sources:
        raise ConfigError("connector found no sources")
    return [(source.uri, _source_job(service, source.uri)) for source in view.sources]


def _file_job(service: PipelineService, path: Path) -> Job:
    async def job(progress: Sink) -> IngestReport:
        return await service.ingest_file(LOCAL_PRINCIPAL, path, progress=progress)

    return job


def _source_job(service: PipelineService, uri: str) -> Job:
    async def job(progress: Sink) -> IngestReport:
        return await service.ingest_source(LOCAL_PRINCIPAL, uri, progress=progress)

    return job


def _dry_run(ctx: Context, service: PipelineService, jobs: list[tuple[str, Job]]) -> int:
    labels = [label for label, _ in jobs]
    if ctx.console.json:
        ctx.console.emit(
            {
                "command": "index",
                "dry_run": True,
                "namespace": service.namespace,
                "would_index": labels,
            }
        )
        return EXIT_OK
    for label in labels:
        ctx.console.line(label)
    ctx.console.note(f"dry run: {counted(len(labels), 'document')}")
    return EXIT_OK


async def _ingest(
    ctx: Context,
    service: PipelineService,
    jobs: list[tuple[str, Job]],
    *,
    fail_fast: bool,
) -> int:
    console = ctx.console
    total = len(jobs)
    reports: list[IngestReport] = []
    failures: list[tuple[str, str]] = []
    for number, (label, job) in enumerate(jobs, 1):
        console.status(f"[{number}/{total}] {label}")

        def report(event: IngestEvent, label: str = label, number: int = number) -> None:
            console.status(f"[{number}/{total}] {label}  {event.stage}")

        try:
            result = await job(report)
        except EXPECTED as exc:
            if fail_fast:
                raise
            failures.append((label, str(exc)))
            console.note(console.red(f"failed {label}: {exc}"))
            continue
        reports.append(result)
        console.note(
            f"indexed {label} -> {result.document_id} "
            f"(pages={result.pages}, chunks={result.chunks})"
        )
    console.clear_status()
    return _report(ctx, service, reports, failures)


def _report(
    ctx: Context,
    service: PipelineService,
    reports: list[IngestReport],
    failures: list[tuple[str, str]],
) -> int:
    console = ctx.console
    pages = sum(item.pages for item in reports)
    chunks = sum(item.chunks for item in reports)
    if console.json:
        console.emit(
            {
                "command": "index",
                "namespace": service.namespace,
                "documents": [item.model_dump(mode="json") for item in reports],
                "failures": [{"source": label, "error": error} for label, error in failures],
            }
        )
        return EXIT_FAILURE if failures else EXIT_OK
    console.line(f"namespace: {service.namespace}")
    console.line(f"indexed {counted(len(reports), 'document')} (pages={pages}, chunks={chunks})")
    if failures:
        console.note(console.red(f"failed {counted(len(failures), 'document')}"))
    return EXIT_FAILURE if failures else EXIT_OK


__all__ = ["add_parser", "run"]
