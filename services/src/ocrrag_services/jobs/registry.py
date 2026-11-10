"""The queue and the worker: admission, cancellation, retry and one job at a time.

OCR costs seconds per page, so `POST /ingest` cannot run inside a request. Jobs are
durable (`jobs_store`: one versioned JSON document per job, or the `jobs` table behind
`OCRAG_JOBS_BACKEND=pg`), one worker runs per node at a time, and the next process —
or, in Postgres mode, any replica — picks up what was queued or running. One node, one
worker, no broker (ADR-0018, ADR-0033). In Postgres mode a claim is
`FOR UPDATE SKIP LOCKED` with a 30 s lease the writer heartbeats; a node that lost its
lease can no longer write the row, and `MAX_PENDING_JOBS` is counted across the cluster.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Iterable, Sequence
from pathlib import Path

import anyio
from anyio.abc import TaskGroup
from ocrrag_core import ConfigError, IngestEvent, OcrRagError, PermanentError, TransientError

from ..documents import authorize_paths, expand_paths
from ..policy import MAX_FILTER_DOCUMENTS
from ..principal import Principal
from ..service import PipelineService
from .batch import apply_unit, validate_batch
from .cluster import claim_loop, heartbeat, sweep_loop
from .job_units import ingest_unit
from .model import (
    TERMINAL_STATES,
    Job,
    JobNotCancellable,
    JobNotRetryable,
    JobRetryActive,
    JobState,
    JobUnit,
    UnitState,
    _describe,
    _fail_running,
    _now,
    _outcome,
    _refresh_progress,
    _unit_error,
)
from .store import DEFAULT_JOBS_ROOT, FileLedger, JobLedger, LeaseLost, reset_interrupted

log = logging.getLogger(__name__)

# A local client does not need an unbounded history; the newest jobs are the useful ones.
MAX_JOBS = 100
# A job interrupted by a restart is retried; a file that kills the process is capped.
MAX_ATTEMPTS = 3
# One worker makes a queue a promise about *when*: past this depth it promises nothing.
MAX_PENDING_JOBS = 32


def _pending_count(jobs: Iterable[Job]) -> int:
    """Unfinished work this node has committed to, whichever caller asked for it."""
    return sum(1 for job in jobs if job.state in (JobState.queued, JobState.running))


class JobRegistry:
    """Jobs live in memory and are journalled to disk; the lock makes ingest sequential."""

    def __init__(
        self,
        service: PipelineService,
        tasks: TaskGroup,
        *,
        root: str | Path | None = DEFAULT_JOBS_ROOT,
        ledger: JobLedger | None = None,
    ) -> None:
        self._service = service
        self._tasks = tasks
        self._jobs: dict[str, Job] = {}
        self._lock = anyio.Lock()
        self._scopes: dict[str, anyio.CancelScope] = {}
        # One durability backend: the file journal (one JSON document per job), or the
        # Postgres `jobs` table behind `OCRAG_JOBS_BACKEND=pg`. `root` only applies to the
        # file backend; the pg factory builds the ledger.
        self._ledger = ledger if ledger is not None else FileLedger(root)
        self._leases = self._ledger.supports_leases
        self._wake = anyio.Event()

    @classmethod
    async def open(
        cls,
        service: PipelineService,
        tasks: TaskGroup,
        *,
        root: str | Path | None = DEFAULT_JOBS_ROOT,
        ledger: JobLedger | None = None,
    ) -> JobRegistry:
        """Reopen the journal and resume what the previous process left unfinished."""
        registry = cls(service, tasks, root=root, ledger=ledger)
        await registry._restore()
        if registry._leases:
            # The two cluster loops: claim queued work, requeue expired leases. The claim
            # loop also wakes on an insert made by this process, so a submission never
            # waits for the poll.
            tasks.start_soon(claim_loop, registry)
            tasks.start_soon(sweep_loop, registry, MAX_ATTEMPTS)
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
        upload_items: Sequence[tuple[str, str, str]] = (),
        reread_id: str = "",
        reread_label: str = "",
        batch_action: str = "",
        batch_ids: Sequence[str] = (),
        batch_labels: Sequence[str] = (),
        batch_attrs: dict[str, str] | None = None,
    ) -> Job:
        """Authorize at submission and make the job durable before answering 202."""
        principal.require("ingest")
        authorize_paths(principal, paths)
        if upload_items and (paths or sources or upload_id or reread_id or batch_action):
            raise ConfigError("an upload batch cannot name other work")
        if len(upload_items) > MAX_FILTER_DOCUMENTS:
            raise ConfigError(f"at most {MAX_FILTER_DOCUMENTS} uploads per batch")
        if upload_id and (paths or sources):
            raise ConfigError("an upload job cannot also name paths or sources")
        if reread_id and (paths or sources or upload_id):
            raise ConfigError("a re-read job names one document and nothing else")
        validate_batch(
            batch_action,
            batch_ids,
            batch_attrs or {},
            other=bool(paths or sources or upload_id or upload_items or reread_id),
        )
        job = Job(
            id=secrets.token_hex(6),
            principal=principal,
            paths=tuple(paths),
            sources=tuple(sources),
            upload_id=upload_id,
            upload_name=upload_name,
            upload_title=upload_title,
            upload_items=tuple(upload_items),
            reread_id=reread_id,
            reread_label=reread_label,
            batch_action=batch_action,
            batch_ids=tuple(batch_ids),
            batch_labels=tuple(batch_labels),
            batch_attrs=dict(batch_attrs or {}),
        )
        # Admission is one decision against the durable store: file mode counts this
        # process, Postgres counts the cluster (advisory lock + count + insert).
        await self._ledger.admit(job, MAX_PENDING_JOBS, _pending_count(self._jobs.values()))
        await self._prune()
        if self._leases:
            self._wake.set()
        else:
            self._jobs[job.id] = job
            self._tasks.start_soon(self._run, job)
        return job

    async def get(self, job_id: str) -> Job | None:
        if self._leases:
            return await self._ledger.load_one(job_id)
        return self._jobs.get(job_id)

    async def cancel(self, principal: Principal, job_id: str) -> Job | None:
        """Ask a job to stop; `None` means the caller may not see it.

        A queued job is terminal immediately: its worker has not started. A running one is
        interrupted through its own cancel scope, so the OCR request in flight is aborted
        rather than left to finish. Cancelling an already cancelled job is a no-op, while a
        finished job refuses: the state it reached is the truth.
        """
        principal.require("ingest")
        if self._leases:
            job = await self._ledger.load_one(job_id)
        else:
            job = self._jobs.get(job_id)
        if job is None or (not principal.sees_every_session() and job.subject != principal.subject):
            return None
        if job.state is JobState.cancelled:
            return job
        if job.state in (JobState.done, JobState.partial, JobState.failed):
            raise JobNotCancellable(f"job {job_id!r} already finished as {job.state.value}")
        job.cancel_requested = True
        scope = self._scopes.get(job.id)
        if self._leases:
            # The flag is monotonic: set it unconditionally and let the owner notice on
            # its next heartbeat (at most five seconds). A queued job nobody owns yet is
            # cancelled atomically; a job mid-claim is caught by the owner's next check.
            await self._ledger.flag_cancel(job.id)
            if scope is not None:
                scope.cancel()
            elif job.state is JobState.queued and await self._ledger.mark_cancelled_if_queued(
                job.id
            ):
                job.state = JobState.cancelled
                job.current = ""
                job.stage = ""
                job.finished_at = _now()
            return job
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
        if self._leases:
            parent = await self._ledger.load_one(job_id)
        else:
            parent = self._jobs.get(job_id)
        if parent is None or (
            not principal.sees_every_session() and parent.subject != principal.subject
        ):
            return None
        if parent.state not in (JobState.failed, JobState.partial):
            raise JobNotRetryable(f"job {job_id!r} is {parent.state.value}, not retryable")
        local_active = any(
            job.retry_of == parent.id and job.state in (JobState.queued, JobState.running)
            for job in self._jobs.values()
        )
        if await self._ledger.has_active_retry(parent.id, local_active):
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
            upload_items=parent.upload_items,
            reread_id=parent.reread_id,
            reread_label=parent.reread_label,
            batch_action=parent.batch_action,
            batch_ids=parent.batch_ids,
            batch_labels=parent.batch_labels,
            batch_attrs=dict(parent.batch_attrs),
            retry_of=parent.id,
            total=len(units) if units else None,
            units=units,
        )
        # Admission again inserts the row itself (pg) or just counts and writes (file);
        # a full queue raises before the child exists anywhere.
        await self._ledger.admit(child, MAX_PENDING_JOBS, _pending_count(self._jobs.values()))
        await self._prune()
        if self._leases:
            self._wake.set()
        else:
            self._jobs[child.id] = child
            self._tasks.start_soon(self._run, child)
        log.info("retrying ingest job %s as %s", parent.id, child.id)
        return child

    async def list(self, principal: Principal) -> tuple[Job, ...]:
        """Only this caller's jobs, newest first: an id is not the only secret."""
        principal.require("ingest")
        sees_all = principal.sees_every_session()
        if self._leases:
            return await self._ledger.list_for(None if sees_all else principal.subject, MAX_JOBS)
        owned = [job for job in self._jobs.values() if sees_all or job.subject == principal.subject]
        owned.sort(key=lambda job: (job.created_at, job.id), reverse=True)
        return tuple(owned[:MAX_JOBS])

    async def _run(self, job: Job, *, claimed: bool = False) -> None:
        async with self._lock:
            # A job cancelled while it waited for the lock never starts. In Postgres mode
            # the claim path hands over an already-`running` row, so it skips the guard.
            if not claimed and job.state is not JobState.queued:
                return
            with anyio.CancelScope() as scope:
                self._scopes[job.id] = scope
                try:
                    if not self._leases:
                        # Postgres stamped state, started_at and attempts at claim time;
                        # the claim already persisted the row.
                        job.state = JobState.running
                        job.started_at = _now()
                        job.attempts += 1
                        await self._journal(job)
                    try:
                        if self._leases:
                            async with anyio.create_task_group() as beat:
                                beat.start_soon(heartbeat, self, job, scope)
                                try:
                                    await self._ingest(job)
                                finally:
                                    beat.cancel_scope.cancel()
                        else:
                            await self._ingest(job)
                    except LeaseLost:
                        # Another node owns the row now: stop writing it. The job's work
                        # is idempotent, so whoever holds the lease finishes the document.
                        log.warning("job %s was fenced out; another node owns it now", job.id)
                        return
                    except OcrRagError as exc:
                        job.error = _describe(exc)
                        _fail_running(job, job.error)
                        job.state = _outcome(job)
                    except Exception as exc:  # boundary: fail the job, not the server
                        log.exception("ingest job %s crashed", job.id)
                        job.error = f"internal error: {type(exc).__name__}"
                        _fail_running(job, job.error)
                        job.state = _outcome(job)
                    else:
                        job.state = _outcome(job)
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
                            try:
                                await self._journal(job)
                            except (LeaseLost, TransientError):
                                log.warning(
                                    "job %s finished but its final state was not saved",
                                    job.id,
                                )
                    if self._leases:
                        # The database is the ledger; the working set stays lean.
                        self._jobs.pop(job.id, None)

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
        if job.batch_action:
            labels = dict(zip(job.batch_ids, job.batch_labels, strict=False))
            job.units = [
                JobUnit(key=item, label=labels.get(item) or item) for item in job.batch_ids
            ]
        elif job.reread_id:
            # One unit, because a re-read is one document: the ledger exists so a restart
            # redoes the whole document instead of half of it — a document write is atomic.
            job.units = [
                JobUnit(key=job.reread_id, label=job.reread_label or job.reread_id),
            ]
        elif job.upload_items:
            job.units = [
                JobUnit(key=str(index), label=name or upload_id)
                for index, (upload_id, name, _) in enumerate(job.upload_items)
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
            if job.batch_action:
                # Finish and journal the current write before observing a cancel. A lease
                # loss still fences the journal and stops this worker at the next checkpoint.
                with anyio.CancelScope(shield=True):
                    await apply_unit(self._service, job, unit)
                    _refresh_progress(job)
                    await self._journal(job)
                await anyio.lowlevel.checkpoint()
                continue
            try:
                report = await ingest_unit(self._service, job, unit, progress)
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

    # --- journal -------------------------------------------------------------

    async def _restore(self) -> None:
        if self._leases:
            # Crash recovery is the sweeper's job: requeue leases that expired and give
            # up queues that already reached the attempt cap. The claim loop finds the
            # work; there is nothing to resume inside this process.
            await self._ledger.sweep(MAX_ATTEMPTS)
            return
        for job in await self._ledger.load():
            self._jobs[job.id] = job
        for job in sorted(self._jobs.values(), key=lambda item: (item.created_at, item.id)):
            if job.state in (JobState.queued, JobState.running):
                outcome = reset_interrupted(job, MAX_ATTEMPTS)
                await self._ledger.save(job)
                if outcome == "resumed":
                    log.info("resuming ingest job %s (attempt %d)", job.id, job.attempts + 1)
                    self._tasks.start_soon(self._run, job)
        await self._prune()

    async def _journal(self, job: Job, *, strict: bool = False) -> None:
        """Persist the whole job; `strict` surfaces the failure for admission paths.

        In Postgres mode every write from a worker is fenced by `lease_owner`: a node
        whose lease expired (and whose job was requeued and claimed elsewhere) gets
        `False` back and stops touching the row instead of overwriting the new owner's
        progress. A transient database failure mid-run is logged and tolerated, like a
        journal disk error was in file mode.
        """
        if self._leases:
            try:
                ok = await self._ledger.save(job, fencing=True, strict=strict)
            except TransientError as exc:
                if strict:
                    raise
                log.exception("cannot journal job %s: %s", job.id, exc)
                return
            if not ok:
                raise LeaseLost(f"job {job.id} is owned by another node now")
            return
        await self._ledger.save(job, strict=strict)

    async def _prune(self) -> None:
        """Cap finished history; the rule lives in the ledger (per caller, global in pg)."""
        stale = await self._ledger.forget_overflow(MAX_JOBS)
        for job_id in stale:
            self._jobs.pop(job_id, None)
