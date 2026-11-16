"""The ledger behind the job registry: one protocol, two backends (ADR-0073 §4, B4).

`JobRegistry` owns the worker; the ledger owns durability. The file backend is the
pre-B4 journal — one versioned JSON document per job under a private directory — and the
Postgres payload is that same document, so both backends read and write one format and
there is nothing to translate between them (`journal.py` owns the mapping).

The protocol is narrow on purpose: `load` for startup, `load_one` for a fresh row,
`save` after every state change, `remove` and `forget_overflow` for pruning, `admit` for
the queue-full refusal, `pending_count` for the `MAX_PENDING_JOBS` accounting, and
`has_active_retry` for the retry conflict. `unsettled_turns` answers "which asked turns
still owe the journal an ending" without the newest-`MAX_JOBS` window: an old question
under a hundred newer jobs must not wait for a restart to be closed (ADR-0117). The cluster
operations (`claim_next`, `sweep`, `heartbeat`, `flag_cancel`, `mark_cancelled_if_queued`,
`list_for`) are `supports_leases` no-ops in the file backend: there is one node and the
in-memory dictionary is the queue.

`reset_interrupted` is the crash-recovery transform shared by the file restore and the
Postgres sweeper — one implementation, one semantics (ADR-0037).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final, Protocol, runtime_checkable

import anyio
from ocrrag_lib_fsutil import ensure_private_dir, write_private_text

from .journal import _dump, _load
from .model import (
    TERMINAL_STATES,
    Job,
    JobDomain,
    JobErrorCode,
    JobQueueFull,
    JobState,
    UnitState,
    _fail_running,
    _now,
    _outcome,
    _refresh_progress,
    _release_running,
)

log = logging.getLogger(__name__)
DEFAULT_JOBS_ROOT: Final[Path] = Path("data/jobs")


class LeaseLost(Exception):
    """A fenced write found the row no longer ours: another node owns the job.

    Deliberately not an `OcrRagError`: it is control flow, caught in `_run`, and the
    job simply stops being written from here on. The node that holds the lease finishes
    the work; every unit write is already idempotent, so a re-run never duplicates.
    """


def unsettled_turn(job: Job) -> bool:
    """A turn the journal still owes an ending: it was asked, it is over, nothing closed it.

    The one predicate behind both ledgers (`FileLedger.unsettled_turns` filters with it,
    `PgJobsLedger.unsettled_turns` states it in SQL): a second reading of "which turns
    still wait" is how a question ends up closed twice or never.
    """
    return (
        job.turn is not None
        and job.turn_question_seq > 0
        and not job.turn_closed
        and job.state in TERMINAL_STATES
    )


def reset_interrupted(job: Job, max_attempts: int) -> str:
    """Crash recovery, shared by the file restore and the pg sweeper.

    Mirrors the pre-B4 `_resume`: a running unit did not finish, so it becomes pending
    again and the job is queued; successful and permanently failed units stay as they
    are; a job that already reached the attempt cap is given up honestly (the ledger is
    kept, with the give-up as the error); an explicit cancel wins over resuming.
    """
    if job.cancel_requested:
        job.state = JobState.cancelled
        _release_running(job)
        job.current = ""
        job.stage = ""
        job.finished_at = _now()
        return "cancelled"
    if job.turn is not None and job.turn_question_seq:
        # A turn is not replayable: its question is already in the dialogue journal, so
        # re-asking it would duplicate the question and could answer it twice. The answer
        # that was in flight is lost; the turn is closed honestly by the registry on
        # startup (ADR-0117).
        job.state = JobState.failed
        job.error = job.error or "interrupted"
        job.error_code = job.error_code or JobErrorCode.interrupted
        _release_running(job)
        _refresh_progress(job)
        job.finished_at = _now()
        return "gave_up"
    for unit in job.units:
        if unit.state is UnitState.running:
            unit.state = UnitState.pending
    job.state = JobState.queued
    job.started_at = None
    job.finished_at = None
    job.error = None
    job.error_code = JobErrorCode.none
    job.current = ""
    job.stage = ""
    _refresh_progress(job)
    if job.attempts >= max_attempts:
        job.error = f"interrupted {job.attempts} times, not retrying"
        job.error_code = JobErrorCode.interrupted
        _fail_running(job, job.error, pending=True, error_code=JobErrorCode.interrupted)
        job.state = _outcome(job)
        job.finished_at = _now()
        return "gave_up"
    return "resumed"


@runtime_checkable
class JobLedger(Protocol):
    """What `JobRegistry` and the cluster loops need from a backend, both modes."""

    supports_leases: bool
    node: str

    async def load(self) -> list[Job]: ...
    async def load_one(self, job_id: str) -> Job | None: ...
    async def save(self, job: Job, *, fencing: bool = False, strict: bool = False) -> bool: ...
    async def remove(self, job_ids: Sequence[str]) -> None: ...
    # Refuses past the budget (`JobQueueFull`) and, where the ledger is shared, a second
    # turn for a dialogue that is still waiting (`TurnRunning`): one process is not the
    # queue, so the rule lives with the rows. The file backend keeps that half in
    # `TurnQueue`, because there the process *is* the queue (ADR-0117 §5).
    async def admit(self, job: Job, limit: int, local_pending: int) -> None: ...
    # The three window questions are asked per domain: an empty `domain` means "both",
    # which is what the conformance suite and a cluster-wide sweep want (ADR-0120).
    async def forget_overflow(
        self, max_jobs: int, *, domain: JobDomain | None = None, subject: str | None = None
    ) -> list[str]: ...
    async def pending_count(
        self, local_pending: int, *, domain: JobDomain | None = None
    ) -> int: ...
    async def has_active_retry(self, parent_id: str, local_active: bool) -> bool: ...
    async def list_for(
        self, subject: str | None, limit: int, *, domain: JobDomain | None = None
    ) -> tuple[Job, ...]: ...
    async def unsettled_turns(self) -> tuple[Job, ...]: ...
    # Cluster operations; no-ops in the file backend (one process is the queue).
    async def claim_next(
        self, lease_seconds: float, *, turns: bool | None = None
    ) -> Job | None: ...
    async def sweep(self, max_attempts: int) -> int: ...
    async def heartbeat(self, job_id: str, lease_seconds: float) -> tuple[bool, bool]: ...
    async def flag_cancel(self, job_id: str) -> None: ...
    async def mark_cancelled_if_queued(self, job_id: str) -> bool: ...
    async def unit_requests(self, job_id: str) -> tuple[Sequence[str], Mapping[str, str]]: ...
    async def request_skip(self, job_id: str, index: int, key: str) -> bool: ...
    async def request_title(self, job_id: str, index: int, key: str, title: str) -> bool: ...
    async def aclose(self) -> None: ...


class FileLedger:
    """The pre-B4 journal on disk; `root=None` keeps everything in memory (tests)."""

    supports_leases = False
    node = "file"

    def __init__(self, root: str | Path | None = DEFAULT_JOBS_ROOT) -> None:
        self._root = None if root is None else Path(root).expanduser()
        self._io_lock = anyio.Lock()

    # --- lifecycle ----------------------------------------------------------

    async def load(self) -> list[Job]:
        if self._root is None:
            return []
        payloads = await anyio.to_thread.run_sync(self._read_all)
        jobs: list[Job] = []
        for payload in payloads:
            try:
                jobs.append(_load(payload))
            except (KeyError, TypeError, ValueError) as exc:
                log.warning("skipping an unreadable job journal entry: %s", exc)
        return jobs

    async def load_one(self, job_id: str) -> Job | None:
        if self._root is None:
            return None
        root = self._root

        def read() -> dict[str, Any] | None:
            path = root / f"{job_id}.json"
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return None
            return payload if isinstance(payload, dict) else None

        payload = await anyio.to_thread.run_sync(read)
        if payload is None:
            return None
        try:
            return _load(payload)
        except (KeyError, TypeError, ValueError):
            return None

    async def save(self, job: Job, *, fencing: bool = False, strict: bool = False) -> bool:
        if self._root is None:
            return True
        async with self._io_lock:
            if strict:
                await anyio.to_thread.run_sync(self._write, job.id, _dump(job))
                return True
            try:
                await anyio.to_thread.run_sync(self._write, job.id, _dump(job))
            except OSError as exc:
                # A journal failure while the worker is mid-job is logged, never fatal.
                log.exception("cannot journal job %s: %s", job.id, exc)
        return True

    async def remove(self, job_ids: Sequence[str]) -> None:
        if self._root is None:
            return
        root = self._root

        def forget() -> None:
            for job_id in job_ids:
                (root / f"{job_id}.json").unlink(missing_ok=True)

        await anyio.to_thread.run_sync(forget)

    async def admit(self, job: Job, limit: int, local_pending: int) -> None:
        if local_pending >= limit:
            raise JobQueueFull(f"{limit} jobs are already unfinished; retry later")
        await self.save(job, strict=True)

    async def forget_overflow(
        self, max_jobs: int, *, domain: JobDomain | None = None, subject: str | None = None
    ) -> list[str]:
        """Same rule as the registry's prune: per subject and domain, newest `max_jobs`."""
        jobs = await self.load()
        by_subject: dict[str, list[Job]] = {}
        for job in jobs:
            if subject is not None and job.subject != subject:
                continue
            if domain is not None and job.domain is not domain:
                continue
            if job.state in TERMINAL_STATES:
                by_subject.setdefault(job.subject, []).append(job)
        stale: list[str] = []
        for finished in by_subject.values():
            finished.sort(key=lambda job: (job.created_at, job.id), reverse=True)
            stale.extend(job.id for job in finished[max_jobs:])
        await self.remove(stale)
        return stale

    # --- accounting ----------------------------------------------------------

    async def pending_count(self, local_pending: int, *, domain: JobDomain | None = None) -> int:
        # One process is the whole file queue, so its own count is the answer; the domain
        # is already baked into it by the caller that counted.
        return local_pending

    async def has_active_retry(self, parent_id: str, local_active: bool) -> bool:
        """Same question the pg backend answers from the cluster; retry is rare, so scan."""
        if local_active:
            return True
        jobs = await self.load()
        return any(
            job.retry_of == parent_id and job.state in (JobState.queued, JobState.running)
            for job in jobs
        )

    async def list_for(
        self, subject: str | None, limit: int, *, domain: JobDomain | None = None
    ) -> tuple[Job, ...]:
        jobs = await self.load()
        owned = [
            job
            for job in jobs
            if (subject is None or job.subject == subject)
            and (domain is None or job.domain is domain)
        ]
        owned.sort(key=lambda job: (job.created_at, job.id), reverse=True)
        return tuple(owned[:limit])

    async def unsettled_turns(self) -> tuple[Job, ...]:
        """Every turn the journal still owes an ending, oldest first, no `MAX_JOBS` cap."""
        jobs = [job for job in await self.load() if unsettled_turn(job)]
        jobs.sort(key=lambda job: (job.created_at, job.id))
        return tuple(jobs)

    # --- cluster no-ops ------------------------------------------------------

    async def claim_next(self, lease_seconds: float, *, turns: bool | None = None) -> Job | None:
        return None

    async def sweep(self, max_attempts: int) -> int:
        return 0

    async def heartbeat(self, job_id: str, lease_seconds: float) -> tuple[bool, bool]:
        return (True, False)

    async def flag_cancel(self, job_id: str) -> None:
        return None

    async def mark_cancelled_if_queued(self, job_id: str) -> bool:
        return False

    async def unit_requests(self, job_id: str) -> tuple[Sequence[str], Mapping[str, str]]:
        # The registry holds the job in memory and mutates it directly.
        return ((), {})

    async def request_skip(self, job_id: str, index: int, key: str) -> bool:
        return False

    async def request_title(self, job_id: str, index: int, key: str, title: str) -> bool:
        return False

    async def aclose(self) -> None:
        return None

    # --- internals -----------------------------------------------------------

    def _write(self, job_id: str, payload: dict[str, Any]) -> None:
        root = self._root
        if root is None:
            raise RuntimeError("in-memory ledger cannot persist jobs")
        ensure_private_dir(root)
        write_private_text(
            root / f"{job_id}.json",
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        )

    def _read_all(self) -> list[dict[str, Any]]:
        root = self._root
        if root is None:
            raise RuntimeError("in-memory ledger cannot read jobs")
        ensure_private_dir(root)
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


__all__ = [
    "FileLedger",
    "JobLedger",
    "LeaseLost",
    "reset_interrupted",
    "unsettled_turn",
]
