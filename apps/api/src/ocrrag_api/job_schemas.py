"""Wire models of a job and its files (ADR-0033, ADR-0092).

Split from `schemas` when a job grew a per-file view; `schemas` keeps the request side.
"""

from __future__ import annotations

from datetime import datetime

from ocrrag_services import IngestReport
from ocrrag_services.jobs import IngestKind, JobErrorCode, JobState, UnitState

from .schemas import ApiModel, Title


class JobFailure(ApiModel):
    """One unit that did not reach the index, named as the job named it."""

    target: str
    error: str
    error_code: JobErrorCode = JobErrorCode.none


class JobUnitStatus(ApiModel):
    """One file of a job: where it stands and what it will be called (ADR-0092).

    `index` is the file's address in `/jobs/{id}/units/{index}`. `title` is the name a
    person typed, empty when the file name stands. `skipped` means its owner took it back.
    """

    index: int
    label: str
    title: str = ""
    state: UnitState
    error: str | None = None
    error_code: JobErrorCode = JobErrorCode.none
    document_id: str = ""
    attempts: int = 0


class JobUnitRename(ApiModel):
    """A name for a file that is still waiting; empty means the file name after all."""

    title: Title


class JobStatus(ApiModel):
    job_id: str
    state: JobState
    # The goal as data: a client words `upload`/`sources`/`paths`/`corpus` itself.
    # `ask` is not a value here: a turn is not a queue entry (ADR-0121).
    kind: IngestKind
    targets: tuple[str, ...] = ()
    target_labels: tuple[str, ...] = ()
    current: str = ""
    # What the pipeline is doing with `current`; a client translates the tokens into words.
    stage: str = ""
    total: int | None
    processed: int
    error: str | None = None
    error_code: JobErrorCode = JobErrorCode.none
    # A retry names the failed parent; empty for a job the client submitted directly.
    retry_of: str = ""
    failures: tuple[JobFailure, ...] = ()
    # Every file of the job, in the order it is read; empty until the job is planned.
    units: tuple[JobUnitStatus, ...] = ()
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    documents: tuple[IngestReport, ...] = ()
    batch_action: str = ""
    batch_ids: tuple[str, ...] = ()
    reread_id: str = ""
    # A re-read that asked for the engine's best reading (ADR-0094): it is the same kind of
    # job and many times slower, so the card has to be able to say which one it is.
    reread_thorough: bool = False


class JobsResponse(ApiModel):
    jobs: tuple[JobStatus, ...]


__all__ = ["JobFailure", "JobStatus", "JobUnitRename", "JobUnitStatus", "JobsResponse"]
