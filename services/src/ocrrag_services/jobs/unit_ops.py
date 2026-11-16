"""One file of a job: take it back, rename it, and say honestly where it stands.

A job is a list of units and the worker that owns it may be another node, so a request
about one unit is never a blind write of the job: it is recorded as intent next to the
ledger (`skip_requested`, `title_requested`) and applied by whoever runs the job. The
view folds that intent in, so the person sees their click at once and the ledger catches
up within a heartbeat (ADR-0092).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ocrrag_core import ConfigError, normalize_title

from ..policy import MAX_DOCUMENT_TITLE_CHARS
from ..principal import Principal
from .job_units import takes_title, unit_title
from .model import (
    TERMINAL_STATES,
    Job,
    JobDomain,
    JobErrorCode,
    JobState,
    JobUnit,
    JobUnitConflict,
    JobUnitNotFound,
    UnitState,
    _refresh_progress,
    classify_job_error,
)

_OPEN = (UnitState.pending, UnitState.running)


@dataclass(frozen=True)
class UnitView:
    """One unit as a client should draw it; `index` is its address in the job."""

    index: int
    label: str
    title: str
    state: UnitState
    error: str | None
    document_id: str
    attempts: int
    error_code: JobErrorCode = JobErrorCode.none


def unit_state(job: Job, unit: JobUnit) -> UnitState:
    """Where the unit stands for its owner: a file taken back is gone the moment it is asked."""
    if unit.state in _OPEN and unit.key in job.skip_requested:
        return UnitState.skipped
    return unit.state


def unit_views(job: Job) -> tuple[UnitView, ...]:
    return tuple(
        UnitView(
            index=index,
            label=unit.label,
            title=unit_title(job, unit),
            state=unit_state(job, unit),
            error=unit.error,
            error_code=unit.error_code or classify_job_error(unit.error),
            document_id=unit.document_id,
            attempts=unit.attempts,
        )
        for index, unit in enumerate(job.units)
    )


async def _owned(registry: Any, principal: Principal, job_id: str) -> Job | None:
    principal.require("ingest")
    job: Job | None = await registry.get(job_id)
    if (
        job is None
        or job.domain is not JobDomain.ingest
        or (not principal.sees_every_session() and job.subject != principal.subject)
    ):
        # Units belong to a file job: a turn has no files to take back or rename, and the
        # queue's routes answer an unknown id rather than confirm a question exists.
        return None
    return job


def _unit_at(job: Job, index: int) -> JobUnit:
    if not 0 <= index < len(job.units):
        raise JobUnitNotFound(f"job {job.id!r} has no file {index}")
    return job.units[index]


async def skip_unit(registry: Any, principal: Principal, job_id: str, index: int) -> Job | None:
    """Take one file back: a waiting one never starts, the one being read is aborted.

    Asking twice is not an error. A file that was read or failed refuses, as does a
    finished job: what happened is the truth, and a read document is removed in the corpus,
    where the removal is confirmed. A batch write is not interruptible mid-document.
    """
    job = await _owned(registry, principal, job_id)
    if job is None:
        return None
    unit = _unit_at(job, index)
    state = unit_state(job, unit)
    if state is UnitState.skipped:
        return job
    if job.state in TERMINAL_STATES:
        raise JobUnitConflict(f"job {job_id!r} already finished as {job.state.value}")
    if state not in _OPEN:
        raise JobUnitConflict(f"file {index} of job {job_id!r} is already {state.value}")
    if state is UnitState.running and job.batch_action:
        raise JobUnitConflict("a batch write in flight cannot be interrupted")
    if registry._leases:
        if not await registry._ledger.request_skip(job.id, index, unit.key):
            raise JobUnitConflict(f"file {index} of job {job_id!r} is no longer waiting")
        job.skip_requested.append(unit.key)
    else:
        job.skip_requested.append(unit.key)
        if unit.state is UnitState.pending:
            unit.state = UnitState.skipped
            _refresh_progress(job)
        await registry._journal(job, strict=True)
    _abort_current(registry, job)
    if job.state is JobState.queued and all(
        unit_state(job, each) is UnitState.skipped for each in job.units
    ):
        # Nothing is left to read: the job was cancelled one file at a time.
        cancelled: Job | None = await registry.cancel(principal, job_id)
        return cancelled
    return job


async def rename_unit(
    registry: Any, principal: Principal, job_id: str, index: int, title: str
) -> Job | None:
    """Name a file that is still waiting; an empty name means the file name after all.

    Only a waiting file: once it is being read the name is already on its way into the
    index, and a read document is renamed in the corpus (ADR-0036).
    """
    job = await _owned(registry, principal, job_id)
    if job is None:
        return None
    unit = _unit_at(job, index)
    if not takes_title(job):
        raise JobUnitConflict("this job's files are not named by hand")
    name = normalize_title(title) if title.strip() else ""
    if title.strip() and not name:
        raise ConfigError(
            f"a title must be a visible line of text, at most {MAX_DOCUMENT_TITLE_CHARS} characters"
        )
    state = unit_state(job, unit)
    if job.state in TERMINAL_STATES or state is not UnitState.pending:
        raise JobUnitConflict(f"file {index} of job {job_id!r} is no longer waiting")
    if registry._leases:
        if not await registry._ledger.request_title(job.id, index, unit.key, name):
            raise JobUnitConflict(f"file {index} of job {job_id!r} is no longer waiting")
        job.title_requested[unit.key] = name
    else:
        job.title_requested[unit.key] = name
        await registry._journal(job, strict=True)
    return job


def _abort_current(registry: Any, job: Job) -> None:
    held = registry._unit_scopes.get(job.id)
    if held is not None and held[0] in job.skip_requested:
        held[1].cancel()


async def absorb(registry: Any, job: Job) -> None:
    """Fold what other nodes asked for into the job this worker holds.

    Called before each unit starts and on every heartbeat. The file ledger has nothing to
    add — its registry mutates the job directly — so this is then only the second half:
    waiting files that were taken back are settled, the one being read is aborted.
    """
    skips, titles = await registry._ledger.unit_requests(job.id)
    job.skip_requested.extend(key for key in skips if key not in job.skip_requested)
    job.title_requested.update(titles)
    for unit in job.units:
        if unit.state is UnitState.pending and unit.key in job.skip_requested:
            unit.state = UnitState.skipped
    _refresh_progress(job)
    _abort_current(registry, job)


__all__ = ["UnitView", "absorb", "rename_unit", "skip_unit", "unit_state", "unit_views"]
