"""In-process ingest jobs: one worker, no broker (ADR-0018).

OCR costs seconds per page, so `POST /ingest` cannot run inside a request. Jobs queue on
an anyio lock, report progress, and die with the process: this is a single local node, not
a scheduler. The worker only calls use cases, never `Pipeline`.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from enum import StrEnum

import anyio
from anyio.abc import TaskGroup
from ocrrag_core import ConfigError, OcrRagError
from ocrrag_services import PipelineService, Principal

log = logging.getLogger(__name__)


class JobState(StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"


@dataclass
class Job:
    id: str
    principal: Principal
    state: JobState = JobState.queued
    total: int | None = None
    processed: int = 0
    error: str | None = None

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

    def submit(self, principal: Principal) -> Job:
        """Authorize at submission: a rejected caller gets 403, not a failed job later."""
        principal.require("ingest")
        job = Job(id=secrets.token_hex(6), principal=principal)
        self._jobs[job.id] = job
        self._tasks.start_soon(self._run, job)
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    async def _run(self, job: Job) -> None:
        async with self._lock:
            job.state = JobState.running
            try:
                sources = await self._service.sources(job.principal)
                if not sources:
                    raise ConfigError("connector found no sources")
                job.total = len(sources)
                for source in sources:
                    await self._service.ingest_source(job.principal, source.uri)
                    job.processed += 1
            except OcrRagError as exc:
                job.state = JobState.failed
                job.error = f"{type(exc).__name__}: {exc}"
            except Exception as exc:  # boundary: a job must fail, not take the server down
                log.exception("ingest job %s crashed", job.id)
                job.state = JobState.failed
                job.error = f"internal error: {type(exc).__name__}"
            else:
                job.state = JobState.done


__all__ = ["Job", "JobRegistry", "JobState"]
