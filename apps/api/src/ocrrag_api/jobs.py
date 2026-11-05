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
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

import anyio
from anyio.abc import TaskGroup
from ocrrag_core import ConfigError, IngestEvent, OcrRagError, PermanentError
from ocrrag_services import IngestReport, PipelineService, Principal, expand_paths
from ocrrag_services.documents import authorize_paths

from .job_journal import _delta, _dump, _load, _replay_delta_log
from .private_fs import ensure_private_dir, open_private, write_private_text

log = logging.getLogger(__name__)

# A local client does not need an unbounded history; the newest jobs are the useful ones.
MAX_JOBS = 100
# A job interrupted by a restart is retried; a file that kills the process is capped.
MAX_ATTEMPTS = 3
DEFAULT_JOBS_ROOT = Path("data/jobs")
# The journal is a published local format: an unknown version is skipped, never guessed.
# Version 2 adds the unit ledger; version 1 journals are migrated on read, never rewritten
# in place until the next state change (ADR-0037).
JOURNAL_VERSION = 2
# A running job appends one small delta per state change; a full snapshot is written at
# start, on compaction and when the job finishes. The cap keeps one job's log bounded
# without rewriting the whole ledger twice per unit (PERF-04).
DELTA_LIMIT_BYTES = 256 * 1024


class JobState(StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    # Some units finished, some failed permanently: the index moved, but not completely.
    partial = "partial"
    failed = "failed"
    cancelled = "cancelled"


class UnitState(StrEnum):
    pending = "pending"
    running = "running"
    done = "done"
    failed = "failed"


# A finished job is history; an unfinished one is work someone is still waiting for.
TERMINAL_STATES: Final[frozenset[JobState]] = frozenset(
    {JobState.done, JobState.partial, JobState.failed, JobState.cancelled}
)


class JobKind(StrEnum):
    """What a job was asked to ingest; the client supplies the words for each kind."""

    upload = "upload"
    sources = "sources"
    paths = "paths"
    corpus = "corpus"
    # One stored document read again: not an ingest, and the client says so differently —
    # it replaced a machine reading instead of adding documents to the index (ADR-0044).
    reread = "reread"


class JobNotCancellable(Exception):
    """The job reached a terminal state before the cancel arrived."""


class JobNotRetryable(Exception):
    """The job is not in a state whose unfinished work can be retried."""


class JobRetryActive(Exception):
    """A retry of the same job is already queued or running."""


def _now() -> datetime:
    return datetime.now(UTC)


def _describe(exc: BaseException) -> str:
    """A failure belongs to the job, so keep the type that tells a client how to react."""
    return f"{type(exc).__name__}: {exc}"


def _unit_error(exc: PermanentError) -> str:
    """A missing upload blob has one useful instruction: send the file again."""
    if str(exc).startswith("blob ") and str(exc).endswith(" is gone"):
        return "Файл больше не хранится на сервере. Загрузите его заново."
    return _describe(exc)


@dataclass
class JobUnit:
    """One document's place in a job, durable across restarts.

    A unit is the recovery boundary: OCR is not checkpointed page by page, because a
    document write is atomic and idempotent. The ledger says which files still need work,
    so a retry never pays for a successful OCR twice (ADR-0037).
    """

    key: str
    label: str
    state: UnitState = UnitState.pending
    attempts: int = 0
    error: str | None = None
    document_id: str = ""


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
    # A re-read names a document that is already in the index, and the label it was shown
    # under: the card must say "Парадигма победы", not a content hash.
    reread_id: str = ""
    reread_label: str = ""
    # A retry is a new job: the failed parent stays honest history and every job id names
    # the work that was actually attempted (ADR-0037).
    retry_of: str = ""
    state: JobState = JobState.queued
    total: int | None = None
    processed: int = 0
    # The entry being read right now: a file name or a source uri. A page counter cannot be
    # known before the OCR runs, but the file it is working on can.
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
    units: list[JobUnit] = field(default_factory=list)
    documents: list[IngestReport] = field(default_factory=list)

    @property
    def subject(self) -> str:
        return self.principal.subject

    @property
    def kind(self) -> JobKind:
        if self.reread_id:
            return JobKind.reread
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
        if self.reread_id:
            return (self.reread_label or self.reread_id,)
        if self.upload_id:
            return (self.upload_name,) if self.upload_name else ()
        if self.sources:
            return self.sources
        if self.paths:
            return self.paths
        return ()

    @property
    def failures(self) -> tuple[JobUnit, ...]:
        return tuple(unit for unit in self.units if unit.state is UnitState.failed)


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
        # One journal writer at a time: a cancel must not be overwritten by a unit write.
        self._journal_lock = anyio.Lock()
        self._scopes: dict[str, anyio.CancelScope] = {}
        self._root = None if root is None else Path(root).expanduser()
        # Last state written for each job: the base a delta is computed against.
        self._written: dict[str, dict[str, Any]] = {}
        # Monotonic journal sequence, so a delta left behind by a crash between the
        # snapshot write and its removal is not applied twice.
        self._journal_seq: dict[str, int] = {}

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
        reread_id: str = "",
        reread_label: str = "",
    ) -> Job:
        """Authorize at submission and make the job durable before answering 202."""
        principal.require("ingest")
        authorize_paths(principal, paths)
        if upload_id and (paths or sources):
            raise ConfigError("an upload job cannot also name paths or sources")
        if reread_id and (paths or sources or upload_id):
            raise ConfigError("a re-read job names one document and nothing else")
        job = Job(
            id=secrets.token_hex(6),
            principal=principal,
            paths=tuple(paths),
            sources=tuple(sources),
            upload_id=upload_id,
            upload_name=upload_name,
            upload_title=upload_title,
            reread_id=reread_id,
            reread_label=reread_label,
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
        if job.state in (JobState.done, JobState.partial, JobState.failed):
            raise JobNotCancellable(f"job {job_id!r} already finished as {job.state.value}")
        job.cancel_requested = True
        scope = self._scopes.get(job.id)
        if scope is not None:
            await self._journal(job, strict=True)
            scope.cancel()
        else:
            job.state = JobState.cancelled
            job.finished_at = _now()
            await self._journal(job, strict=True)
        return job

    async def retry(self, principal: Principal, job_id: str) -> Job | None:
        """Start a new job over the parent's unfinished units; the parent never mutates.

        A failed or partial job is history, not a paused job: reopening it would erase the
        difference between what was attempted and what the client sees now. The child has
        `retry_of` and copies only failed and pending units, so successful OCR is not paid
        for twice. An active retry is a conflict; a second click while it runs must not
        start parallel work on the same files.
        """
        principal.require("ingest")
        parent = self._jobs.get(job_id)
        if parent is None or (
            not principal.sees_every_session() and parent.subject != principal.subject
        ):
            return None
        if parent.state not in (JobState.failed, JobState.partial):
            raise JobNotRetryable(f"job {job_id!r} is {parent.state.value}, not retryable")
        active = next(
            (
                job
                for job in self._jobs.values()
                if job.retry_of == parent.id and job.state in (JobState.queued, JobState.running)
            ),
            None,
        )
        if active is not None:
            raise JobRetryActive(f"job {job_id!r} already has an active retry")
        # An empty ledger means the parent failed before it could snapshot its work (an
        # empty connector, for example). Retrying it re-plans from the current source, while
        # a non-empty ledger is a snapshot and must not silently grow to include new files.
        units = [
            JobUnit(key=unit.key, label=unit.label)
            for unit in parent.units
            if unit.state in (UnitState.failed, UnitState.pending)
        ]
        if parent.units and not units:
            raise JobNotRetryable(f"job {job_id!r} has nothing left to retry")
        child = Job(
            id=secrets.token_hex(6),
            principal=parent.principal,
            paths=parent.paths,
            sources=parent.sources,
            upload_id=parent.upload_id,
            upload_name=parent.upload_name,
            upload_title=parent.upload_title,
            reread_id=parent.reread_id,
            reread_label=parent.reread_label,
            retry_of=parent.id,
            total=len(units) if units else None,
            units=units,
        )
        self._jobs[child.id] = child
        await self._journal(child, strict=True)
        await self._prune()
        self._tasks.start_soon(self._run, child)
        log.info("retrying ingest job %s as %s", parent.id, child.id)
        return child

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
                        job.error = _describe(exc)
                        self._fail_running(job, job.error)
                        job.state = self._outcome(job)
                    except Exception as exc:  # boundary: fail the job, not the server
                        log.exception("ingest job %s crashed", job.id)
                        job.error = f"internal error: {type(exc).__name__}"
                        self._fail_running(job, job.error)
                        job.state = self._outcome(job)
                    else:
                        job.state = self._outcome(job)
                    finally:
                        # Reaching here through Cancelled means the scope was cancelled:
                        # a shutdown is not an intent to cancel, so only an explicit
                        # request makes the state terminal.
                        if job.cancel_requested and job.state is JobState.running:
                            job.state = JobState.cancelled
                finally:
                    self._scopes.pop(job.id, None)
                    if job.state in TERMINAL_STATES:
                        job.current = ""
                        job.stage = ""
                        job.finished_at = _now()
                        with anyio.CancelScope(shield=True):
                            await self._journal(job)

    @staticmethod
    def _fail_running(job: Job, error: str, *, pending: bool = False) -> None:
        """A systemic failure belongs to the unit in flight; giving up also fails pending."""
        states = (UnitState.running, UnitState.pending) if pending else (UnitState.running,)
        for unit in job.units:
            if unit.state in states:
                unit.state = UnitState.failed
                unit.error = unit.error or error
        _refresh_progress(job)

    @staticmethod
    def _outcome(job: Job) -> JobState:
        """Finish honestly: all done, some done, or nothing done."""
        if not job.units:
            return JobState.failed
        done = sum(1 for unit in job.units if unit.state is UnitState.done)
        if done == len(job.units):
            return JobState.done
        return JobState.partial if done else JobState.failed

    async def _prepare(self, job: Job) -> None:
        """Snapshot the work once; a restart or a retry reads the same list.

        `paths` is expanded here rather than at submission so a directory is read once,
        in the worker, where its cost does not delay the 202. The snapshot is journaled
        before the first document is touched, so the next process knows what was planned
        even if it never got to finish the first file.
        """
        if job.units:
            _refresh_progress(job)
            return
        if job.reread_id:
            # One unit, because a re-read is one document: the ledger exists so a restart
            # redoes the whole document instead of half of it — a document write is atomic.
            job.units = [
                JobUnit(key=job.reread_id, label=job.reread_label or job.reread_id),
            ]
        elif job.upload_id:
            job.units = [
                JobUnit(key=job.upload_id, label=job.upload_name or job.upload_id),
            ]
        elif job.paths:
            authorize_paths(job.principal, job.paths)
            files = await anyio.to_thread.run_sync(
                expand_paths, tuple(Path(path) for path in job.paths)
            )
            job.units = [JobUnit(key=str(file.resolve()), label=file.name) for file in files]
        elif job.sources:
            job.units = [JobUnit(key=uri, label=uri) for uri in job.sources]
        else:
            view = await self._service.sources(job.principal)
            if not view.sources:
                raise ConfigError("connector found no sources")
            job.units = [JobUnit(key=source.uri, label=source.uri) for source in view.sources]
        _refresh_progress(job)

    async def _ingest(self, job: Job) -> None:
        # The pipeline owns the stage names; the job only remembers the last one it heard.
        # The callback is synchronous because the pipeline calls it in this same task, just
        # before starting the work: no queue, no thread, no chance of a stale stage.
        def progress(event: IngestEvent) -> None:
            job.stage = str(event.stage)

        await self._prepare(job)
        await self._journal(job)
        for unit in job.units:
            # Done is done, and a permanent failure stays failed for this job: only a new
            # retry job resets it. A unit left running by a crash is retried below.
            if unit.state in (UnitState.done, UnitState.failed):
                continue
            job.current = unit.label
            job.stage = ""
            unit.state = UnitState.running
            unit.attempts += 1
            await self._journal(job)
            try:
                report = await self._ingest_unit(job, unit, progress)
            except PermanentError as exc:
                # One damaged file is not a broken pipeline: record it and keep going.
                unit.state = UnitState.failed
                unit.error = _unit_error(exc)
                _refresh_progress(job)
                await self._journal(job)
                continue
            unit.state = UnitState.done
            unit.error = None
            unit.document_id = report.document_id
            job.documents.append(report)
            _refresh_progress(job)
            await self._journal(job)

    async def _ingest_unit(
        self,
        job: Job,
        unit: JobUnit,
        progress: Callable[[IngestEvent], None],
    ) -> IngestReport:
        if job.reread_id:
            return await self._service.reread_document(
                job.principal, job.reread_id, progress=progress
            )
        if job.upload_id:
            return await self._service.ingest_upload(
                job.principal,
                job.upload_id,
                title=job.upload_title,
                name=job.upload_name,
                progress=progress,
            )
        if job.paths:
            return await self._service.ingest_file(job.principal, Path(unit.key), progress=progress)
        return await self._service.ingest_source(job.principal, unit.key, progress=progress)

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
            self._written[job.id] = _dump(job)
            self._journal_seq[job.id] = int(payload.get("journal_seq") or 0)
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
        # A unit that was in flight did not finish: its document write may or may not have
        # landed, and re-running is idempotent. Successful and permanently failed units
        # stay as they are; only pending work is attempted again.
        for unit in job.units:
            if unit.state is UnitState.running:
                unit.state = UnitState.pending
        job.state = JobState.queued
        job.started_at = None
        job.finished_at = None
        job.error = None
        job.current = ""
        job.stage = ""
        _refresh_progress(job)
        if job.attempts >= MAX_ATTEMPTS:
            # Giving up is not the same as failing everything: keep the units that did
            # land in the index and report the rest, instead of dropping the ledger.
            job.error = f"interrupted {job.attempts} times, not retrying"
            self._fail_running(job, job.error, pending=True)
            job.state = self._outcome(job)
            job.finished_at = _now()
            await self._journal(job)
            return
        await self._journal(job)
        log.info("resuming ingest job %s (attempt %d)", job.id, job.attempts + 1)
        self._tasks.start_soon(self._run, job)

    async def _journal(self, job: Job, *, strict: bool = False) -> None:
        """Persist the change, not the whole ledger: deltas while running (PERF-04)."""
        if self._root is None:
            return
        async with self._journal_lock:
            payload = _dump(job)
            previous = self._written.get(job.id)
            sequence = self._journal_seq.get(job.id, 0) + 1
            try:
                if previous is None or strict or job.state in TERMINAL_STATES:
                    payload["journal_seq"] = sequence
                    await anyio.to_thread.run_sync(self._write, job.id, payload)
                    await anyio.to_thread.run_sync(self._clear_delta, job.id)
                else:
                    delta = _delta(previous, payload)
                    if delta is None:
                        return
                    delta["seq"] = sequence
                    size = await anyio.to_thread.run_sync(self._append_delta, job.id, delta)
                    if size > DELTA_LIMIT_BYTES:
                        await anyio.to_thread.run_sync(self._write, job.id, payload)
                        await anyio.to_thread.run_sync(self._clear_delta, job.id)
                self._written[job.id] = payload
                self._journal_seq[job.id] = sequence
            except OSError as exc:
                if strict:
                    raise
                log.exception("cannot journal job %s: %s", job.id, exc)

    def _write(self, job_id: str, payload: dict[str, Any]) -> None:
        root = self._root
        if root is None:
            return
        ensure_private_dir(root)
        write_private_text(
            root / f"{job_id}.json",
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        )

    def _append_delta(self, job_id: str, delta: dict[str, Any]) -> int:
        """Append one JSON line and return the log's size, for the compaction check."""
        root = self._root
        if root is None:
            return 0
        ensure_private_dir(root)
        path = root / f"{job_id}.jsonl"
        line = json.dumps(delta, ensure_ascii=False, separators=(",", ":")) + "\n"
        with open_private(path, "a") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
        return path.stat().st_size

    def _clear_delta(self, job_id: str) -> None:
        root = self._root
        if root is not None:
            (root / f"{job_id}.jsonl").unlink(missing_ok=True)

    def _read_all(self) -> list[dict[str, Any]]:
        root = self._root
        if root is None:
            return []
        ensure_private_dir(root)
        payloads: list[dict[str, Any]] = []
        for path in sorted(root.glob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                log.warning("skipping job journal %s: %s", path, exc)
                continue
            if not isinstance(payload, dict):
                continue
            _replay_delta_log(payload, root / f"{path.stem}.jsonl")
            payloads.append(payload)
        return payloads

    async def _prune(self) -> None:
        """Cap each caller's finished history; another caller's jobs are not ours to drop."""
        by_subject: dict[str, list[Job]] = {}
        for job in self._jobs.values():
            if job.state in TERMINAL_STATES:
                by_subject.setdefault(job.subject, []).append(job)
        stale: list[str] = []
        for finished in by_subject.values():
            finished.sort(key=lambda job: (job.created_at, job.id), reverse=True)
            stale.extend(job.id for job in finished[MAX_JOBS:])
        for job_id in stale:
            self._jobs.pop(job_id, None)
        if stale:
            await anyio.to_thread.run_sync(self._forget, stale)

    def _forget(self, job_ids: list[str]) -> None:
        if self._root is None:
            return
        for job_id in job_ids:
            (self._root / f"{job_id}.json").unlink(missing_ok=True)
            (self._root / f"{job_id}.jsonl").unlink(missing_ok=True)


def _refresh_progress(job: Job) -> None:
    """Progress is the ledger, not a second counter that can disagree with it."""
    job.total = len(job.units)
    job.processed = sum(1 for unit in job.units if unit.state in (UnitState.done, UnitState.failed))


__all__ = [
    "DEFAULT_JOBS_ROOT",
    "JOURNAL_VERSION",
    "MAX_ATTEMPTS",
    "MAX_JOBS",
    "Job",
    "JobKind",
    "JobNotCancellable",
    "JobNotRetryable",
    "JobRegistry",
    "JobRetryActive",
    "JobState",
    "JobUnit",
    "UnitState",
]
