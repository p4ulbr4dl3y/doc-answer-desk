"""One file of a job: take it back, name it, read it again (ADR-0092).

A unit is addressed by its position in the job, which never changes once the job is
planned: `/jobs/{id}/units/{index}`. Every route answers with the job, so a client redraws
the card from one response.
"""

from __future__ import annotations

from typing import Annotated

from litestar import delete, patch, post
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.exceptions import NotFoundException
from litestar.params import FromPath, JSONBody, Parameter
from ocrrag_services import Principal
from ocrrag_services.jobs import Job, JobUnitNotFound

from ..job_schemas import JobStatus, JobUnitRename
from ..openapi import JOB_ERRORS
from .jobs import _job_status

UnitIndex = Annotated[int, Parameter(ge=0)]


def _answer(job: Job | None, job_id: str) -> JobStatus:
    if job is None:
        raise NotFoundException(detail=f"unknown job {job_id!r}")
    return _job_status(job)


@delete("/jobs/{job_id:str}/units/{index:int}", status_code=202, responses=JOB_ERRORS)
async def skip_job_unit(
    job_id: FromPath[str],
    index: FromPath[UnitIndex],
    principal: NamedDependency[Principal],
    state: State,
) -> JobStatus:
    """Take one file back: a waiting file never starts, the one being read is aborted.

    The job goes on to its next file. Asking twice is not an error; a file that was already
    read or failed is a conflict — a read document is removed in the corpus, not here.
    """
    try:
        return _answer(await state.jobs.skip_unit(principal, job_id, index), job_id)
    except JobUnitNotFound as exc:
        raise NotFoundException(detail=str(exc)) from exc


@patch("/jobs/{job_id:str}/units/{index:int}", responses=JOB_ERRORS)
async def rename_job_unit(
    job_id: FromPath[str],
    index: FromPath[UnitIndex],
    data: JSONBody[JobUnitRename],
    principal: NamedDependency[Principal],
    state: State,
) -> JobStatus:
    """Name a file that is still waiting; an empty title means the file name after all.

    A file that is being read or was read is a conflict: a document is renamed in the
    corpus. A title that is not a visible line of text is refused, not dropped.
    """
    try:
        return _answer(await state.jobs.rename_unit(principal, job_id, index, data.title), job_id)
    except JobUnitNotFound as exc:
        raise NotFoundException(detail=str(exc)) from exc


@post("/jobs/{job_id:str}/units/{index:int}/retry", status_code=202, responses=JOB_ERRORS)
async def retry_job_unit(
    job_id: FromPath[str],
    index: FromPath[UnitIndex],
    principal: NamedDependency[Principal],
    state: State,
) -> JobStatus:
    """Read one failed or unread file of a finished job again, as a new job of one file."""
    try:
        return _answer(await state.jobs.retry(principal, job_id, unit=index), job_id)
    except JobUnitNotFound as exc:
        raise NotFoundException(detail=str(exc)) from exc
