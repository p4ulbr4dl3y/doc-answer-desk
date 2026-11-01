"""Durable single-node ingest jobs: one worker, a file journal instead of a broker.

OCR costs seconds per page, so `POST /ingest` cannot run inside a request. Jobs queue on an
anyio lock, report progress, and survive a restart: every state change is written to
`<root>/<job_id>.json`, and the next process resumes what was queued or running. This is a
single local node, not a scheduler (ADR-0018, ADR-0033).
"""

from __future__ import annotations

import json
import logging
import os
import secrets
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

import anyio
from anyio.abc import TaskGroup
from ocrrag_core import ConfigError, OcrRagError
from ocrrag_services import IngestReport, PipelineService, Principal, expand_paths

log = logging.getLogger(__name__)

# A local client does not need an unbounded history; the newest jobs are the useful ones.
MAX_JOBS = 100
# A job interrupted by a restart is retried. A file that kills the process every time must
# eventually be reported as failed instead of looping forever, so attempts are capped.
MAX_ATTEMPTS = 3
DEFAULT_JOBS_ROOT = Path("data/jobs")
# The journal is a published local format: an unknown version is skipped, never guessed.
JOURNAL_VERSION = 1


class JobState(StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"
    cancelled = "cancelled"


class JobKind(StrEnum):
    """What a job was asked to ingest; the client supplies the words for each kind."""

    upload = "upload"
    sources = "sources"
    paths = "paths"
    corpus = "corpus"


class JobNotCancellable(Exception):
    """The job reached a terminal state before the cancel arrived."""


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Job:
    id: str
    principal: Principal
    paths: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    # An upload names bytes already staged on disk; the name and title travel with the job
    # so a restart does not lose the file name the client sent (ADR-0033).
    upload_id: str = ""
    upload_name: str = ""
    upload_title: str = ""
    state: JobState = JobState.queued
    total: int | None = None
    processed: int = 0
    # The entry being read right now: an upload name or a source uri. A page counter cannot
    # be known before the OCR runs, but the file it is working on can.
    current: str = ""
    # What the pipeline is doing with that entry. Empty is a normal value: a job restored
    # from an older journal has no stage, and a finished one has nothing left to do.
    stage: str = ""
    # Durable intent, not a flag on the CancelScope: a cancelled job must stay cancelled
    # after a restart instead of being resumed as an interrupted one.
    cancel_requested: bool = False
    error: str | None = None
    created_at: datetime = field(default_factory=_now)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    attempts: int = 0
    documents: list[IngestReport] = field(default_factory=list)

    @property
    def subject(self) -> str:
        return self.principal.subject

    @property
    def kind(self) -> JobKind:
        if self.upload_id:
            return JobKind.upload
        if self.sources:
            return JobKind.sources
        if self.paths:
            return JobKind.paths
        return JobKind.corpus

    @property
    def targets(self) -> tuple[str, ...]:
        """The entries the job names, in the vocabulary of its kind."""
        if self.upload_id:
            return (self.upload_name,) if self.upload_name else ()
        if self.sources:
            return self.sources
        if self.paths:
            return self.paths
        return ()


class JobRegistry:
    """Jobs live in memory and are journalled to disk; the lock makes ingest sequential."""

    def __init__(
        self,
        service: PipelineService,
        tasks: TaskGroup,
        *,
        root: str | Path | None = DEFAULT_JOBS_ROOT,
    ) -> None:
        self._service = service
        self._tasks = tasks
        self._jobs: dict[str, Job] = {}
        self._lock = anyio.Lock()
        self._scopes: dict[str, anyio.CancelScope] = {}
        self._root = None if root is None else Path(root).expanduser()

    @classmethod
    async def open(
        cls,
        service: PipelineService,
        tasks: TaskGroup,
        *,
        root: str | Path | None = DEFAULT_JOBS_ROOT,
    ) -> JobRegistry:
        """Reopen the journal and resume what the previous process left unfinished."""
        registry = cls(service, tasks, root=root)
        await registry._restore()
        return registry

    async def submit(
        self,
        principal: Principal,
        *,
        paths: Sequence[str] = (),
        sources: Sequence[str] = (),
        upload_id: str = "",
        upload_name: str = "",
        upload_title: str = "",
    ) -> Job:
        """Authorize at submission and make the job durable before answering 202."""
        principal.require("ingest")
        if upload_id and (paths or sources):
            raise ConfigError("an upload job cannot also name paths or sources")
        job = Job(
            id=secrets.token_hex(6),
            principal=principal,
            paths=tuple(paths),
            sources=tuple(sources),
            upload_id=upload_id,
            upload_name=upload_name,
            upload_title=upload_title,
        )
        self._jobs[job.id] = job
        await self._journal(job)
        await self._prune()
        self._tasks.start_soon(self._run, job)
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    async def cancel(self, principal: Principal, job_id: str) -> Job | None:
        """Ask a job to stop; `None` means the caller may not see it.

        A queued job is terminal immediately: its worker has not started. A running one is
        interrupted through its own cancel scope, so the OCR request in flight is aborted
        rather than left to finish. Cancelling an already cancelled job is a no-op, while a
        finished job refuses: the state it reached is the truth.
        """
        principal.require("ingest")
        job = self._jobs.get(job_id)
        if job is None or (not principal.sees_every_session() and job.subject != principal.subject):
            return None
        if job.state is JobState.cancelled:
            return job
        if job.state in (JobState.done, JobState.failed):
            raise JobNotCancellable(f"job {job_id!r} already finished as {job.state.value}")
        job.cancel_requested = True
        scope = self._scopes.get(job.id)
        if scope is not None:
            scope.cancel()
        else:
            job.state = JobState.cancelled
            job.finished_at = _now()
            await self._journal(job)
        return job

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
            # A job cancelled while it waited for the lock never starts.
            if job.state is not JobState.queued:
                return
            with anyio.CancelScope() as scope:
                self._scopes[job.id] = scope
                try:
                    job.state = JobState.running
                    job.started_at = _now()
                    job.attempts += 1
                    await self._journal(job)
                    try:
                        await self._ingest(job)
                    except OcrRagError as exc:
                        job.state = JobState.failed
                        job.error = f"{type(exc).__name__}: {exc}"
                    except Exception as exc:  # boundary: fail the job, not the server
                        log.exception("ingest job %s crashed", job.id)
                        job.state = JobState.failed
                        job.error = f"internal error: {type(exc).__name__}"
                    else:
                        job.state = JobState.done
                    finally:
                        # Reaching here through Cancelled means the scope was cancelled:
                        # a shutdown is not an intent to cancel, so only an explicit
                        # request makes the state terminal.
                        if job.cancel_requested and job.state is JobState.running:
                            job.state = JobState.cancelled
                finally:
                    self._scopes.pop(job.id, None)
                    if job.state in (JobState.done, JobState.failed, JobState.cancelled):
                        job.current = ""
                        job.stage = ""
                        job.finished_at = _now()
                        with anyio.CancelScope(shield=True):
                            await self._journal(job)

    async def _ingest(self, job: Job) -> None:
        # The pipeline owns the stage names; the job only remembers the last one it heard.
        # The callback is synchronous because the pipeline calls it in this same task, just
        # before starting the work: no queue, no thread, no chance of a stale stage.
        def progress(stage: str) -> None:
            job.stage = stage

        if job.upload_id:
            job.total = 1
            job.current = job.upload_name
            job.stage = ""
            await self._journal(job)
            job.documents.append(
                await self._service.ingest_upload(
                    job.principal,
                    job.upload_id,
                    title=job.upload_title,
                    name=job.upload_name,
                    progress=progress,
                )
            )
            job.processed += 1
            return
        if job.paths:
            files = await anyio.to_thread.run_sync(
                expand_paths, tuple(Path(path) for path in job.paths)
            )
            job.total = len(files)
            for file in files:
                job.current = file.name
                job.stage = ""
                await self._journal(job)
                job.documents.append(
                    await self._service.ingest_file(job.principal, file, progress=progress)
                )
                job.processed += 1
            return
        if job.sources:
            job.total = len(job.sources)
            for uri in job.sources:
                job.current = uri
                job.stage = ""
                await self._journal(job)
                job.documents.append(
                    await self._service.ingest_source(job.principal, uri, progress=progress)
                )
                job.processed += 1
            return
        view = await self._service.sources(job.principal)
        if not view.sources:
            raise ConfigError("connector found no sources")
        job.total = len(view.sources)
        for source in view.sources:
            job.current = source.uri
            job.stage = ""
            await self._journal(job)
            job.documents.append(
                await self._service.ingest_source(job.principal, source.uri, progress=progress)
            )
            job.processed += 1

    # --- journal -------------------------------------------------------------

    async def _restore(self) -> None:
        if self._root is None:
            return
        payloads = await anyio.to_thread.run_sync(self._read_all)
        for payload in payloads:
            try:
                job = _load(payload)
            except (KeyError, TypeError, ValueError) as exc:
                log.warning("skipping an unreadable job journal entry: %s", exc)
                continue
            self._jobs[job.id] = job
        for job in sorted(self._jobs.values(), key=lambda item: (item.created_at, item.id)):
            if job.state in (JobState.queued, JobState.running):
                await self._resume(job)
        await self._prune()

    async def _resume(self, job: Job) -> None:
        """A queued job was never started; a running one died with its process."""
        if job.cancel_requested:
            job.state = JobState.cancelled
            job.current = ""
            job.finished_at = _now()
            await self._journal(job)
            return
        job.state = JobState.queued
        job.started_at = None
        job.finished_at = None
        job.error = None
        if job.attempts >= MAX_ATTEMPTS:
            job.state = JobState.failed
            job.error = f"interrupted {job.attempts} times, not retrying"
            job.finished_at = _now()
            await self._journal(job)
            return
        await self._journal(job)
        log.info("resuming ingest job %s (attempt %d)", job.id, job.attempts + 1)
        self._tasks.start_soon(self._run, job)

    async def _journal(self, job: Job, *, strict: bool = False) -> None:
        """Write the whole job atomically; a failure while running is logged, not fatal."""
        if self._root is None:
            return
        payload = _dump(job)
        try:
            await anyio.to_thread.run_sync(self._write, job.id, payload)
        except OSError as exc:
            if strict:
                raise
            log.exception("cannot journal job %s: %s", job.id, exc)

    def _write(self, job_id: str, payload: dict[str, Any]) -> None:
        root = self._root
        if root is None:
            return
        root.mkdir(parents=True, exist_ok=True)
        target = root / f"{job_id}.json"
        temporary = root / f".{job_id}.json.tmp"
        try:
            with temporary.open("w", encoding="utf-8") as file:
                json.dump(payload, file, ensure_ascii=False, separators=(",", ":"))
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)

    def _read_all(self) -> list[dict[str, Any]]:
        root = self._root
        if root is None:
            return []
        root.mkdir(parents=True, exist_ok=True)
        payloads: list[dict[str, Any]] = []
        for path in sorted(root.glob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                log.warning("skipping job journal %s: %s", path, exc)
                continue
            if isinstance(payload, dict):
                payloads.append(payload)
        return payloads

    async def _prune(self) -> None:
        """Cap the finished history; an unfinished job is never dropped."""
        finished = sorted(
            (
                job
                for job in self._jobs.values()
                if job.state in (JobState.done, JobState.failed, JobState.cancelled)
            ),
            key=lambda job: (job.created_at, job.id),
            reverse=True,
        )
        stale = [job.id for job in finished[MAX_JOBS:]]
        for job_id in stale:
            self._jobs.pop(job_id, None)
        if stale:
            await anyio.to_thread.run_sync(self._forget, stale)

    def _forget(self, job_ids: list[str]) -> None:
        if self._root is None:
            return
        for job_id in job_ids:
            (self._root / f"{job_id}.json").unlink(missing_ok=True)


def _dump(job: Job) -> dict[str, Any]:
    return {
        "version": JOURNAL_VERSION,
        "id": job.id,
        "principal": job.principal.model_dump(mode="json"),
        "paths": list(job.paths),
        "sources": list(job.sources),
        "upload_id": job.upload_id,
        "upload_name": job.upload_name,
        "upload_title": job.upload_title,
        "state": job.state.value,
        "total": job.total,
        "processed": job.processed,
        "current": job.current,
        "stage": job.stage,
        "cancel_requested": job.cancel_requested,
        "error": job.error,
        "created_at": job.created_at.isoformat(),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "attempts": job.attempts,
        "documents": [report.model_dump(mode="json") for report in job.documents],
    }


def _load(payload: dict[str, Any]) -> Job:
    if payload.get("version") != JOURNAL_VERSION:
        raise ValueError(f"unsupported journal version {payload.get('version')!r}")
    return Job(
        id=str(payload["id"]),
        principal=Principal.model_validate(payload["principal"]),
        paths=tuple(str(item) for item in payload.get("paths", [])),
        sources=tuple(str(item) for item in payload.get("sources", [])),
        upload_id=str(payload.get("upload_id") or ""),
        upload_name=str(payload.get("upload_name") or ""),
        upload_title=str(payload.get("upload_title") or ""),
        state=JobState(payload["state"]),
        total=None if payload.get("total") is None else int(payload["total"]),
        processed=int(payload.get("processed") or 0),
        current=str(payload.get("current") or ""),
        stage=str(payload.get("stage") or ""),
        cancel_requested=bool(payload.get("cancel_requested")),
        error=None if payload.get("error") is None else str(payload["error"]),
        created_at=_time(payload["created_at"]),
        started_at=_time(payload["started_at"]) if payload.get("started_at") else None,
        finished_at=_time(payload["finished_at"]) if payload.get("finished_at") else None,
        attempts=int(payload.get("attempts") or 0),
        documents=[IngestReport.model_validate(item) for item in payload.get("documents", [])],
    )


def _time(value: object) -> datetime:
    """A journal timestamp; a naive value is read as UTC so two jobs stay comparable."""
    parsed = datetime.fromisoformat(str(value))
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


__all__ = [
    "DEFAULT_JOBS_ROOT",
    "JOURNAL_VERSION",
    "MAX_ATTEMPTS",
    "MAX_JOBS",
    "Job",
    "JobKind",
    "JobNotCancellable",
    "JobRegistry",
    "JobState",
]
