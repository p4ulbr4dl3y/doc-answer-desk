"""`ocrrag-worker`: consume the shared ingest queue until terminated.

Same image as `ocrrag-api`, different command: no socket, no auth, no routes. Startup
refuses when there is no shared queue (`OCRAG_JOBS_BACKEND` is not `pg`): a worker that
cannot see the API's jobs would idle while uploads stall, so the misconfiguration fails
here instead (fail-closed, ADR-0074 §2).

    ocrrag-worker --spec configs/pipeline/production.yaml
"""

from __future__ import annotations

import argparse
import logging
import os
from collections.abc import Sequence
from pathlib import Path

import anyio
from ocrrag_core import ConfigError
from ocrrag_services import (
    DEFAULT_SESSIONS_ROOT,
    DEFAULT_UPLOADS_ROOT,
    ChatService,
    PipelineService,
)
from ocrrag_services.jobs import JobRegistry, open_jobs_ledger

log = logging.getLogger("ocrrag.worker")


async def _serve(spec: Path, uploads_root: Path, sessions_root: Path) -> None:
    ledger = open_jobs_ledger(None)
    if not ledger.supports_leases:
        raise ConfigError(
            "ocrrag-worker needs the shared Postgres queue (OCRAG_JOBS_BACKEND=pg); "
            "with a file journal the API runs its own jobs (OCRAG_PARSE_WORKER=off)"
        )
    service = await PipelineService.open(spec, uploads_root=uploads_root)
    # Turns are queued next to ingests, so the worker writes answers too: the chat owns the
    # same journal the API reads, chosen by `OCRAG_SESSIONS_BACKEND` (ADR-0117).
    chat = ChatService.attach(service, sessions_root)
    try:
        async with anyio.create_task_group() as tasks:
            await JobRegistry.open(service, tasks, ledger=ledger, chat=chat)
            log.info("parse worker consuming the shared queue")
            await anyio.sleep_forever()
    finally:
        await ledger.aclose()
        await service.aclose()


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    uploads_root = Path(
        os.environ.get("OCRAG_UPLOADS_ROOT", str(DEFAULT_UPLOADS_ROOT))
    ).expanduser()
    sessions_root = Path(
        os.environ.get("OCRAG_SESSIONS_ROOT", str(DEFAULT_SESSIONS_ROOT))
    ).expanduser()
    anyio.run(_serve, args.spec, uploads_root, sessions_root)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ocrrag-worker",
        description="Consume the shared Postgres ingest queue (no HTTP surface).",
    )
    parser.add_argument("--spec", required=True, type=Path, help="pipeline spec (yaml)")
    return parser
