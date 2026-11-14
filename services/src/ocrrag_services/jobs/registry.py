"""The queue and the worker: admission, cancellation, retry and one job per lane at a time.

OCR costs seconds per page, so `POST /ingest` cannot run inside a request. Jobs are
durable (`jobs_store`: one versioned JSON document per job, or the `jobs` table behind
`OCRAG_JOBS_BACKEND=pg`), a node runs one ingest and one turn at a time, and the next
process — or, in Postgres mode, any replica — picks up what was queued or running. One
node, one worker per lane, no broker (ADR-0018, ADR-0033). In Postgres mode a claim is
`FOR UPDATE SKIP LOCKED` with a 30 s lease the writer heartbeats; a node that lost its
lease can no longer write the row, and `MAX_PENDING_JOBS` is counted across the cluster.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

import anyio
from anyio.abc import TaskGroup
from ocrrag_core import ConfigError, OcrRagError, TransientError

from ..documents import authorize_paths
from ..policy import MAX_FILTER_DOCUMENTS
from ..principal import Principal
from ..service import PipelineService
from .batch import validate_batch
from .cluster import claim_loop, heartbeat, sweep_loop
from .job_units import checked_titles
from .model import (
    MAX_JOBS,
    TERMINAL_STATES,
    Job,
    JobNotCancellable,
    JobNotRetryable,
    JobRetryActive,
    JobState,
    JobUnitNotFound,
    _describe,
    _fail_running,
    _now,
    _outcome,
    _refresh_progress,
    _release_running,
    retry_child,
    retry_units,
)
from .store import DEFAULT_JOBS_ROOT, FileLedger, JobLedger, LeaseLost, reset_interrupted
from .turns import MAX_PENDING_TURNS, TurnQueue, TurnWatch, run_turn
from .unit_ops import rename_unit, skip_unit
from .worker import ingest, planned_units

if TYPE_CHECKING:
    from ..sessions import ChatService

log = logging.getLogger(__name__)

# A job interrupted by a restart is retried; a file that kills the process is capped.
MAX_ATTEMPTS = 3
# One worker makes a queue a promise about *when*: past this depth it promises nothing.
MAX_PENDING_JOBS = 32


def _pending_count(jobs: Iterable[Job]) -> int:
    """Unfinished work this node has committed to, whichever caller asked for it."""
    return sum(1 for job in jobs if job.state in (JobState.queued, JobState.running))


class JobRegistry(TurnQueue):
    """Jobs live in memory and are journalled to disk; a lock per lane makes each sequential."""

    def __init__(
        self,
        service: PipelineService,
        tasks: TaskGroup,
        *,
        root: str | Path | None = DEFAULT_JOBS_ROOT,
        ledger: JobLedger | None = None,
        chat: ChatService | None = None,
    ) -> None:
        self._service = service
        self._tasks = tasks
        # Where a queued turn writes its answer; `None` on a node that only ingests.
        self._chat = chat
        self._jobs: dict[str, Job] = {}
        self._lanes = (anyio.Lock(), anyio.Lock())  # ingest, turns: one of each at a time
        # Turns are serialized per dialogue, not per queue: this one lock guards the
        # "does this dialogue already have a turn" question and the submit behind it.
        self._turn_lock = anyio.Lock()
        self._scopes: dict[str, anyio.CancelScope] = {}
        # The live edge of a running turn, by job: followers come and go, the work does not.
        self._watches: dict[str, TurnWatch] = {}
        # Dialogue turns that answer inside their request (`POST /ask`): no ledger row, so
        # the queue remembers them here — see `TurnQueue.inline_turn`.
        self._inline: set[tuple[str, str]] = set()
        # The unit in flight, by job: its key and the scope that aborts only that file.
        self._unit_scopes: dict[str, tuple[str, anyio.CancelScope]] = {}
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
        consume: bool = True,
        chat: ChatService | None = None,
    ) -> JobRegistry:
        """Reopen the journal and resume what the previous process left unfinished.

        `consume=False` submits and observes but never runs: the API in front of a parse
        worker (ADR-0074 §6) admits to the shared queue while `ocrrag-worker` claims it.
        """
        registry = cls(service, tasks, root=root, ledger=ledger, chat=chat)
        await registry._restore()
        if registry._leases and consume:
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
        source_titles: dict[str, str] | None = None,
        upload_id: str = "",
        upload_name: str = "",
        upload_title: str = "",
        upload_items: Sequence[tuple[str, str, str]] = (),
        reread_id: str = "",
        reread_label: str = "",
        reread_thorough: bool = False,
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
            source_titles=checked_titles(sources, source_titles),
            upload_id=upload_id,
            upload_name=upload_name,
            upload_title=upload_title,
            upload_items=tuple(upload_items),
            reread_id=reread_id,
            reread_label=reread_label,
            reread_thorough=reread_thorough and bool(reread_id),
            batch_action=batch_action,
            batch_ids=tuple(batch_ids),
            batch_labels=tuple(batch_labels),
            batch_attrs=dict(batch_attrs or {}),
        )
        job.units = planned_units(job)
        if job.units:
            _refresh_progress(job)
        await self._admit(job)
        return job

    async def _admit(self, job: Job, *, turn: bool = False) -> None:
        """Accept one unit of work, or refuse because the queue is already long.

        Admission is one decision against the durable store: file mode counts this
        process, Postgres counts the cluster and refuses a second turn for a dialogue
        that is still waiting — the partial unique index is that promise, the local lock
        only spares a round trip. A turn gets its own headroom on top of the ingest
        budget: a queue of documents must not silence a person waiting for an answer.

        Housekeeping comes after the row is in, and it can fail on its own. The caller is
        then told the submission failed, so the row must not stay: an admitted job nobody
        heard about is work with no follower — for a turn, a dialogue that stays busy and
        a question no one will ever answer.
        """
        budget = MAX_PENDING_JOBS + (MAX_PENDING_TURNS if turn else 0)
        await self._ledger.admit(job, budget, _pending_count(self._jobs.values()))
        try:
            await self._prune()
        except (TransientError, OSError) as exc:
            await self._withdraw(job, exc)
            raise
        if turn and not self._leases:
            # Registered before the worker starts, but only where the turn will actually
            # run: a watch belongs to the node whose process emits the frames. On a
            # cluster another node may claim the turn, and a local watch would then never
            # be fed and never be closed, which is a follower waiting forever.
            self._watches[job.id] = TurnWatch()
        if self._leases:
            self._wake.set()
        else:
            self._jobs[job.id] = job
            self._tasks.start_soon(self._run, job)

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
        return await self._stop(job)

    async def _stop(self, job: Job) -> Job:
        """The one way to stop runnable work, whichever permission reached here."""
        if job.state is JobState.cancelled:
            return job
        if job.state in (JobState.done, JobState.partial, JobState.failed):
            raise JobNotCancellable(f"job {job.id!r} already finished as {job.state.value}")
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

    async def skip_unit(self, principal: Principal, job_id: str, index: int) -> Job | None:
        return await skip_unit(self, principal, job_id, index)

    async def rename_unit(
        self, principal: Principal, job_id: str, index: int, title: str
    ) -> Job | None:
        return await rename_unit(self, principal, job_id, index, title)

    async def retry(
        self, principal: Principal, job_id: str, *, unit: int | None = None
    ) -> Job | None:
        """Start a new job over the parent's unfinished units; the parent never mutates.

        A finished job is history, not a paused job: reopening it would erase the
        difference between what was attempted and what the client sees now. The child has
        `retry_of` and copies only failed and unread units — with the names they had — so
        successful OCR is not paid for twice and a cancelled job resumes where it stopped.
        Files taken back stay taken back. `unit` narrows the child to one file. An active
        retry is a conflict; a second click must not start parallel work on the same files.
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
        if parent.state not in (JobState.failed, JobState.partial, JobState.cancelled):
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
        units = retry_units(parent, unit)
        if unit is not None and not 0 <= unit < len(parent.units):
            raise JobUnitNotFound(f"job {job_id!r} has no file {unit}")
        if parent.units and not units:
            raise JobNotRetryable(f"job {job_id!r} has nothing left to retry")
        child = retry_child(parent, units)
        # Admission again inserts the row itself (pg) or just counts and writes (file);
        # a full queue raises before the child exists anywhere.
        await self._admit(child)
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
        async with self._lanes[job.turn is not None]:
            # A job cancelled while it waited for the lock never starts. In Postgres mode
            # the claim path hands over an already-`running` row, so it skips the guard.
            if not claimed and job.state is not JobState.queued:
                # Cancelled while it waited for the lock: nothing runs. A follower has to
                # hear that, or it waits for frames that will never come.
                self._close_watch(job.id)
                return
            if job.turn is not None:
                # The claim path (another node's admission, or a restart's restoration)
                # arrives here without a watch: the follower on *this* node listens to the
                # ledger instead, and the one that can see frames gets this one.
                self._watches.setdefault(job.id, TurnWatch())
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
                            _release_running(job)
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
                    # A follower reads the frames it holds and then its stream ends; the
                    # answer itself is already in the dialogue journal.
                    self._close_watch(job.id)

    def _close_watch(self, job_id: str) -> None:
        """End every follower of this turn: the frames are done, the answer is journaled."""
        watch = self._watches.pop(job_id, None)
        if watch is not None:
            watch.finish()

    async def _ingest(self, job: Job) -> None:
        """One job per lane at a time: an ingest reads documents, a turn asks a question."""
        if job.turn is not None:
            await run_turn(self, job)
            return
        await ingest(self, job)

    async def journal(self, job: Job, *, strict: bool = False) -> None:
        """Persist the whole job, for the turn worker's own checkpoints."""
        await self._journal(job, strict=strict)

    # --- journal -------------------------------------------------------------

    async def _restore(self) -> None:
        if self._leases:
            # Crash recovery is the sweeper's job: requeue leases that expired and give
            # up queues that already reached the attempt cap. The claim loop finds the
            # work; there is nothing to resume inside this process.
            await self._ledger.sweep(MAX_ATTEMPTS)
            await self._close_orphan_turns()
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
        await self._close_orphan_turns()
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

    async def _withdraw(self, job: Job, exc: BaseException) -> None:
        """Undo an admission the caller is about to hear failed.

        Best effort by necessity: a ledger that cannot be pruned may also not be writable,
        and the request must still carry the error it came with, not the one the cleanup
        ran into. A row that outlives its refusal is logged, never started here.
        """
        try:
            await self._ledger.remove([job.id])
        except (TransientError, OSError) as again:
            log.exception("cannot withdraw job %s after a failed prune: %s", job.id, again)
        else:
            log.info("withdrew job %s: housekeeping after admission failed: %s", job.id, exc)
