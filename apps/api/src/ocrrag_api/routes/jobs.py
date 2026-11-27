"""Ingest and job routes: queue, poll, stream, cancel and retry durable jobs (ADR-0033)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

import anyio
from litestar import get, post
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.exceptions import NotFoundException, ValidationException
from litestar.params import FromPath, JSONBody, Parameter
from litestar.response import ServerSentEvent, ServerSentEventMessage
from ocrrag_services import Principal
from ocrrag_services.jobs import (
    IngestKind,
    Job,
    JobKind,
    JobRegistry,
    UnitState,
    classify_job_error,
    unit_views,
)

from ..job_schemas import JobFailure, JobsResponse, JobStatus, JobUnitStatus
from ..openapi import INGEST_ERRORS, JOB_ERRORS, JOB_LIST_ERRORS, event_stream
from ..schemas import IngestAccepted, IngestRequest
from .common import JOB_STREAM_POLL_S, SSE_HEADERS, _json

# A stream must not turn `poll=0` into a busy loop on the event loop. The screen already
# polls at half a second, so the floor is invisible to a normal client and still fast
# enough to feel live.
JOB_STREAM_MIN_POLL_S = 0.25
# An idle queue has nothing to say; a comment keeps a proxy or browser from dropping the
# connection without inventing an event that a client would have to ignore.
JOB_STREAM_KEEP_ALIVE_S = 15.0


@post("/ingest", status_code=202, responses=INGEST_ERRORS)
async def ingest(
    principal: NamedDependency[Principal],
    state: State,
    data: JSONBody[IngestRequest | None] = None,
) -> IngestAccepted:
    """Queue ingest; no body means the connector corpus, a body names paths or sources.

    `paths` names files on this host and is local-only: a token names connector entries
    (`sources`) or uploads bytes instead. `titles` maps a listed source to the name a person
    typed for it; a key that is not in `sources` is refused. OCR is slow, so the request
    only observes authorization and enqueues; progress, timestamps and per-document results
    live on
    `/jobs/{id}`.
    """
    request = data or IngestRequest()
    job = await state.jobs.submit(
        principal, paths=request.paths, sources=request.sources, source_titles=request.titles
    )
    return IngestAccepted(job_id=job.id, state=job.state)


@get("/jobs", responses=JOB_LIST_ERRORS)
async def jobs(
    principal: NamedDependency[Principal],
    state: State,
    kind: Annotated[str | None, Parameter(description="only jobs of this ingest kind")] = None,
) -> JobsResponse:
    """This caller's ingests, newest first: a client need not remember ids across restarts.

    The queue is a window over documents, not over the ledger: a turn is a job too, but
    its surface is the dialogue, so it is not here and `?kind=ask` is not a value (ADR-0121).
    """
    listed = await state.jobs.list(principal, kinds=None if kind is None else (_kind_filter(kind),))
    return JobsResponse(jobs=tuple(_job_status(job) for job in listed))


def _kind_filter(kind: str) -> JobKind:
    """The queue kind named by a client, or a 400: an unknown value is not a filter."""
    try:
        wanted = IngestKind(kind)
    except ValueError:
        raise ValidationException(detail=f"unknown ingest kind {kind!r}") from None
    return JobKind(wanted.value)


@get(
    "/jobs/stream",
    responses={
        **JOB_LIST_ERRORS,
        200: event_stream("the queue as it changes: snapshot, then the smallest event"),
    },
)
async def jobs_stream(
    principal: NamedDependency[Principal],
    state: State,
    poll: Annotated[float, Parameter(ge=0, le=30)] = JOB_STREAM_POLL_S,
) -> ServerSentEvent:
    """The queue as it changes: a snapshot, then `stage`, `processed` or `state`.

    It carries the queue, not the ledger: a turn never appears here (ADR-0121). The scope
    check happens before the stream opens, so a token without `ingest` gets a normal 403
    instead of a connection that closes without saying why.
    """
    principal.require("ingest")
    return ServerSentEvent(_stream_jobs(state.jobs, principal, poll), headers=SSE_HEADERS)


@get("/jobs/{job_id:str}", responses=JOB_ERRORS)
async def job_status(
    job_id: FromPath[str], principal: NamedDependency[Principal], state: State
) -> JobStatus:
    job = await state.jobs.get(job_id)
    if job is None or (not principal.sees_every_session() and job.subject != principal.subject):
        raise NotFoundException(detail=f"unknown job {job_id!r}")
    return _job_status(job)


def _job_status(job: Job) -> JobStatus:
    """The queue's view of one job: only an ingest is a queue entry (ADR-0121).

    A turn answers exactly like an unknown id. The dialogue surface is where a question
    exists, and a different code here would confirm to whoever holds `ingest` that one
    was asked — the id is not the only thing the answer would leak.
    """
    kind = job.ingest_kind
    if kind is None:
        raise NotFoundException(detail=f"unknown job {job.id!r}")
    units = tuple(
        JobUnitStatus(
            index=unit.index,
            label=unit.label,
            title=unit.title,
            state=unit.state,
            error=unit.error,
            error_code=unit.error_code,
            document_id=unit.document_id,
            attempts=unit.attempts,
        )
        for unit in unit_views(job)
    )
    # Counted from the same view the files are drawn from: a file taken back a moment
    # ago has left the total even if the worker has not written that down yet.
    kept = [unit for unit in units if unit.state is not UnitState.skipped]
    return JobStatus(
        job_id=job.id,
        state=job.state,
        kind=kind,
        targets=job.targets,
        target_labels=job.target_labels,
        current=job.current,
        stage=job.stage,
        total=len(kept) if units else job.total,
        processed=(
            sum(unit.state in (UnitState.done, UnitState.failed) for unit in kept)
            if units
            else job.processed
        ),
        units=units,
        error=job.error,
        error_code=job.error_code or classify_job_error(job.error),
        retry_of=job.retry_of,
        failures=tuple(
            JobFailure(
                target=unit.label,
                error=unit.error or "failed",
                error_code=unit.error_code or classify_job_error(unit.error),
            )
            for unit in job.failures
        ),
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        documents=tuple(job.documents),
        batch_action=job.batch_action,
        batch_ids=job.batch_ids,
        reread_id=job.reread_id,
        reread_thorough=job.reread_thorough,
    )


@post("/jobs/{job_id:str}/cancel", status_code=202, responses=JOB_ERRORS)
async def cancel_job(
    job_id: FromPath[str], principal: NamedDependency[Principal], state: State
) -> JobStatus:
    """Stop a queued or running job; the current OCR request is interrupted.

    A running job is marked as cancelling here and becomes `cancelled` on its next await;
    the client sees that through the same polling it already does. Cancelling twice is not
    an error, but cancelling a finished job is a state conflict.
    """
    job = await state.jobs.cancel(principal, job_id)
    if job is None:
        raise NotFoundException(detail=f"unknown job {job_id!r}")
    return _job_status(job)


@post("/jobs/{job_id:str}/retry", status_code=202, responses=JOB_ERRORS)
async def retry_job(
    job_id: FromPath[str], principal: NamedDependency[Principal], state: State
) -> JobStatus:
    """Retry a failed, partial or cancelled job's unfinished units, as a new job.

    The parent stays terminal: its history is what happened, and the child's `retry_of`
    makes the relationship visible. The child keeps the names the files had, and leaves out
    the files their owner took back. A retry that is already queued or running is a
    conflict rather than a second worker racing the same files.
    """
    job = await state.jobs.retry(principal, job_id)
    if job is None:
        raise NotFoundException(detail=f"unknown job {job_id!r}")
    return _job_status(job)


def _job_change(previous: JobStatus | None, current: JobStatus) -> tuple[str, str] | None:
    """The smallest event that explains what changed, or nothing when nothing did.

    A new job and a terminal transition carry the whole status: a client needs both to
    draw a card. A stage or counter move is one field, so the frame stays small on a job
    that runs for minutes.
    """
    if previous is None or previous.state != current.state:
        return "state", current.model_dump_json()
    if previous.stage != current.stage:
        return "stage", _json({"job_id": current.job_id, "stage": current.stage})
    if previous.processed != current.processed:
        return "processed", _json(
            {"job_id": current.job_id, "processed": current.processed, "total": current.total}
        )
    if previous != current:
        return "state", current.model_dump_json()
    return None


async def _stream_jobs(
    registry: JobRegistry, principal: Principal, poll: float
) -> AsyncIterator[dict[str, str] | ServerSentEventMessage]:
    """Push the queue: one snapshot on connect, then only what changed.

    The snapshot exists because a screen may attach mid-upload and has no history to
    diff against; after it, an idle queue sends nothing but a periodic keep-alive comment.
    `poll` is floored so a caller cannot turn the stream into a busy loop.
    """
    delay = max(poll, JOB_STREAM_MIN_POLL_S)
    seen: dict[str, JobStatus] = {}
    snapshot_sent = False
    last_sent = anyio.current_time()
    while True:
        current = {job.id: _job_status(job) for job in await registry.list(principal)}
        sent = False
        if not snapshot_sent:
            snapshot_sent = True
            sent = True
            yield {
                "event": "snapshot",
                "data": JobsResponse(jobs=tuple(current.values())).model_dump_json(),
            }
        else:
            for job_id, status in current.items():
                change = _job_change(seen.get(job_id), status)
                if change is not None:
                    name, data = change
                    sent = True
                    yield {"event": name, "data": data}
        # A job that fell out of `MAX_INGEST_JOBS` disappears from the list without an event:
        # the snapshot is a window, not a ledger, and the screen already has its result.
        seen = current
        now = anyio.current_time()
        if sent:
            last_sent = now
        elif now - last_sent >= JOB_STREAM_KEEP_ALIVE_S:
            # `comment` is part of SSE: browsers ignore it, so existing clients see the
            # same protocol while a silent queue no longer looks like a dead connection.
            yield ServerSentEventMessage(comment="keep-alive", data=None)
            last_sent = now
        await anyio.sleep(delay)
