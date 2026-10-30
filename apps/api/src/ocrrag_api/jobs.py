"""In-process ingest jobs: one worker, no broker (ADR-0018).

OCR costs seconds per page, so `POST /ingest` cannot run inside a request. Jobs queue on
an anyio lock, report progress, and die with the process: this is a single local node, not
a scheduler. The worker only calls use cases, never `Pipeline`.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

import anyio
from anyio.abc import TaskGroup
from ocrrag_core import ConfigError, OcrRagError
from ocrrag_services import IngestReport, PipelineService, Principal, expand_paths

log = logging.getLogger(__name__)

# A local client does not need an unbounded history; the newest jobs are the useful ones.
MAX_JOBS = 100


class JobState(StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Job:
    id: str
    principal: Principal
    paths: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    state: JobState = JobState.queued
    total: int | None = None
    processed: int = 0
    error: str | None = None
    created_at: datetime = field(default_factory=_now)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    documents: list[IngestReport] = field(default_factory=list)

    @property
    def subject(self) -> str:
        return self.principal.subject


class JobRegistry:
    """Jobs live in memory; the lock makes ingest sequential, which a local GPU wants."""

    def __init__(self, service: PipelineService, tasks: TaskGroup) -> None:
        self._service = service
        self._tasks = tasks
        self._jobs: dict[str, Job] = {}
        self._lock = anyio.Lock()

    def submit(
        self,
        principal: Principal,
        *,
        paths: Sequence[str] = (),
        sources: Sequence[str] = (),
    ) -> Job:
        """Authorize at submission: a rejected caller gets 403, not a failed job later."""
        principal.require("ingest")
        job = Job(
            id=secrets.token_hex(6),
            principal=principal,
            paths=tuple(paths),
            sources=tuple(sources),
        )
        self._jobs[job.id] = job
        self._tasks.start_soon(self._run, job)
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def list(self, principal: Principal) -> tuple[Job, ...]:
        """Only this caller's jobs, newest first: an id is not the only secret."""
        principal.require("ingest")
        owned = [
            job
            for job in self._jobs.values()
            if principal.sees_every_session() or job.subject == principal.subject
        ]
        owned.sort(key=lambda job: (job.created_at, job.id), reverse=True)
        return tuple(owned[:MAX_JOBS])

    async def _run(self, job: Job) -> None:
        async with self._lock:
            job.state = JobState.running
            job.started_at = _now()
            try:
                await self._ingest(job)
            except OcrRagError as exc:
                job.state = JobState.failed
                job.error = f"{type(exc).__name__}: {exc}"
            except Exception as exc:  # boundary: a job must fail, not take the server down
                log.exception("ingest job %s crashed", job.id)
                job.state = JobState.failed
                job.error = f"internal error: {type(exc).__name__}"
            else:
                job.state = JobState.done
            finally:
                job.finished_at = _now()

    async def _ingest(self, job: Job) -> None:
        if job.paths:
            files = await anyio.to_thread.run_sync(
                expand_paths, tuple(Path(path) for path in job.paths)
            )
            job.total = len(files)
            for file in files:
                job.documents.append(await self._service.ingest_file(job.principal, file))
                job.processed += 1
            return
        if job.sources:
            job.total = len(job.sources)
            for uri in job.sources:
                job.documents.append(await self._service.ingest_source(job.principal, uri))
                job.processed += 1
            return
        sources = await self._service.sources(job.principal)
        if not sources:
            raise ConfigError("connector found no sources")
        job.total = len(sources)
        for source in sources:
            job.documents.append(await self._service.ingest_source(job.principal, source.uri))
            job.processed += 1


__all__ = ["Job", "JobRegistry", "JobState"]
