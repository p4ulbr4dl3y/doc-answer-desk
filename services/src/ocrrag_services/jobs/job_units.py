"""Execute one ingest unit from a durable job."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from ocrrag_core import IngestEvent

from ..views import IngestReport
from .model import Job, JobUnit

if TYPE_CHECKING:
    from ..service import PipelineService


async def ingest_unit(
    service: PipelineService,
    job: Job,
    unit: JobUnit,
    progress: Callable[[IngestEvent], None],
) -> IngestReport:
    if job.reread_id:
        return await service.reread_document(job.principal, job.reread_id, progress=progress)
    if job.upload_items:
        upload_id, name, title = job.upload_items[int(unit.key)]
        return await service.ingest_upload(
            job.principal, upload_id, title=title, name=name, progress=progress
        )
    if job.upload_id:
        return await service.ingest_upload(
            job.principal,
            job.upload_id,
            title=job.upload_title,
            name=job.upload_name,
            progress=progress,
        )
    if job.paths:
        return await service.ingest_file(job.principal, Path(unit.key), progress=progress)
    return await service.ingest_source(job.principal, unit.key, progress=progress)
