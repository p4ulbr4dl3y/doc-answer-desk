"""Execute one ingest unit from a durable job."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from ocrrag_core import ConfigError, IngestEvent, normalize_title

from ..policy import MAX_DOCUMENT_TITLE_CHARS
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
        return await service.reread_document(
            job.principal,
            job.reread_id,
            progress=progress,
            effort="thorough" if job.reread_thorough else "auto",
        )
    title = unit_title(job, unit)
    if job.upload_items:
        upload_id, name, _ = job.upload_items[int(unit.key)]
        return await service.ingest_upload(
            job.principal, upload_id, title=title, name=name, progress=progress
        )
    if job.upload_id:
        return await service.ingest_upload(
            job.principal,
            job.upload_id,
            title=title,
            name=job.upload_name,
            progress=progress,
        )
    if job.paths:
        return await service.ingest_file(job.principal, Path(unit.key), progress=progress)
    return await service.ingest_source(job.principal, unit.key, title=title, progress=progress)


def takes_title(job: Job) -> bool:
    """Whether this job's units are files a person can name: not paths, re-reads, batches."""
    return not (job.batch_action or job.reread_id or job.paths)


def unit_title(job: Job, unit: JobUnit) -> str:
    """The name the document will get: the one typed last wins, even an empty one."""
    if not takes_title(job):
        return ""
    if unit.key in job.title_requested:
        return job.title_requested[unit.key]
    if job.upload_items:
        return job.upload_items[int(unit.key)][2]
    if job.upload_id:
        return job.upload_title
    return job.source_titles.get(unit.key, "")


def checked_titles(sources: Sequence[str], titles: Mapping[str, str] | None) -> dict[str, str]:
    """The names a job may carry for its connector entries, checked before it is durable.

    A title names an entry the same request lists: a key that is not among `sources` is a
    name for a file nobody asked to read. A blank title is not a name and is not kept. A
    typed one that is not a title is refused rather than dropped, for the reason a rename
    refuses it: a name that silently became the file name looks like a successful save.
    """
    typed = {uri: title for uri, title in (titles or {}).items() if title.strip()}
    unknown = sorted(set(typed) - set(sources))
    if unknown:
        raise ConfigError(f"titles name sources the request does not list: {unknown[:3]}")
    named = {uri: normalize_title(title) for uri, title in typed.items()}
    if not all(named.values()):
        raise ConfigError(
            f"a title must be a visible line of text, at most {MAX_DOCUMENT_TITLE_CHARS} characters"
        )
    return named
