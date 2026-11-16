"""What the worker does with one job: plan its units, then read them one at a time.

Split from `registry` so admission and the run loop stay readable: the registry decides
*which* job runs and who may touch it, this module decides what running means (ADR-0033,
ADR-0037, ADR-0092).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import anyio
from ocrrag_core import ConfigError, IngestEvent, PermanentError

from ..documents import authorize_paths, expand_paths
from .batch import apply_unit
from .job_units import ingest_unit
from .model import (
    Job,
    JobErrorCode,
    JobUnit,
    UnitState,
    _refresh_progress,
    _unit_error,
    classify_job_error,
)
from .unit_ops import absorb

# A unit in one of these states is not touched again by this job: done is done, a
# permanent failure waits for a retry job, and a taken-back file stays taken back.
_SETTLED = (UnitState.done, UnitState.failed, UnitState.skipped)


def planned_units(job: Job) -> list[JobUnit]:
    """The units a job names outright, known without touching a disk or a connector.

    Planned at submission, so a queued job already shows its files and one of them can be
    taken back or renamed before the worker gets to it (ADR-0092). A directory and "the
    whole source" are expanded later, in the worker, where the cost does not delay the 202.
    """
    if job.batch_action:
        labels = dict(zip(job.batch_ids, job.batch_labels, strict=False))
        return [JobUnit(key=item, label=labels.get(item) or item) for item in job.batch_ids]
    if job.reread_id:
        # One unit, because a re-read is one document: the ledger exists so a restart
        # redoes the whole document instead of half of it — a document write is atomic.
        return [JobUnit(key=job.reread_id, label=job.reread_label or job.reread_id)]
    if job.upload_items:
        return [
            JobUnit(key=str(index), label=name or upload_id)
            for index, (upload_id, name, _) in enumerate(job.upload_items)
        ]
    if job.upload_id:
        return [JobUnit(key=job.upload_id, label=job.upload_name or job.upload_id)]
    if job.sources and not job.paths:
        return [JobUnit(key=uri, label=uri) for uri in job.sources]
    return []


async def prepare(registry: Any, job: Job) -> None:
    """Snapshot the work once; a restart or a retry reads the same list.

    The snapshot is journaled before the first document is touched, so the next process
    knows what was planned even if it never got to finish the first file.
    """
    if not job.units:
        job.units = planned_units(job)
    if not job.units and job.paths:
        authorize_paths(job.principal, job.paths)
        files = await anyio.to_thread.run_sync(
            expand_paths, tuple(Path(path) for path in job.paths)
        )
        job.units = [JobUnit(key=str(file.resolve()), label=file.name) for file in files]
    elif not job.units:
        view = await registry._service.sources(job.principal)
        if not view.sources:
            raise ConfigError("connector found no sources")
        job.units = [JobUnit(key=source.uri, label=source.uri) for source in view.sources]
    _refresh_progress(job)


async def ingest(registry: Any, job: Job) -> None:
    # The pipeline owns the stage names; the job only remembers the last one it heard.
    # The callback is synchronous because the pipeline calls it in this same task, just
    # before starting the work: no queue, no thread, no chance of a stale stage.
    def progress(event: IngestEvent) -> None:
        job.stage = str(event.stage)

    await prepare(registry, job)
    await registry._journal(job)
    for unit in job.units:
        # A unit left running by a crash is retried below.
        if unit.state in _SETTLED:
            continue
        job.current = unit.label
        job.stage = ""
        unit.state = UnitState.running
        unit.attempts += 1
        await registry._journal(job)
        # Order matters: the ledger says `running` first, requests are read second. A
        # request is accepted only while the ledger still says `pending`, so every
        # accepted one was written before this read and is seen by it.
        await absorb(registry, job)
        if unit.key in job.skip_requested:
            unit.state = UnitState.skipped
            unit.attempts -= 1
            _refresh_progress(job)
            await registry._journal(job)
            continue
        if job.batch_action:
            # Finish and journal the current write before observing a cancel. A lease
            # loss still fences the journal and stops this worker at the next checkpoint.
            with anyio.CancelScope(shield=True):
                await apply_unit(registry._service, job, unit)
                _refresh_progress(job)
                await registry._journal(job)
            await anyio.lowlevel.checkpoint()
            continue
        report = None
        # The unit has its own scope inside the job's: taking one file back aborts its
        # OCR request and nothing else, while a job cancel still unwinds through both.
        with anyio.CancelScope() as scope:
            registry._unit_scopes[job.id] = (unit.key, scope)
            try:
                report = await ingest_unit(registry._service, job, unit, progress)
            except PermanentError as exc:
                # One damaged file is not a broken pipeline: record it and keep going.
                unit.state = UnitState.failed
                unit.error = _unit_error(exc)
                unit.error_code = classify_job_error(unit.error, exc=exc)
            finally:
                registry._unit_scopes.pop(job.id, None)
        if report is not None:
            unit.state = UnitState.done
            unit.error = None
            unit.error_code = JobErrorCode.none
            unit.document_id = report.document_id
            job.documents.append(report)
        elif unit.state is UnitState.running:
            unit.state = UnitState.skipped
        _refresh_progress(job)
        await registry._journal(job)


__all__ = ["ingest", "planned_units", "prepare"]
