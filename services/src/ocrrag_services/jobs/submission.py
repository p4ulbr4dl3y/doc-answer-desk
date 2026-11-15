"""What a client asked for, turned into the one job that can carry it.

Rules about a job's own fields live here, not in the registry: they are the same for every
caller and they are checked before the ledger hears of the job, so a client gets a `400`
instead of a queued row that fails in a worker with a puzzle about its payload. The
registry keeps the parts that are its own — who may submit, and admission.
"""

from __future__ import annotations

import secrets
from collections.abc import Sequence

from ocrrag_core import ConfigError

from ..policy import MAX_FILTER_DOCUMENTS
from ..principal import Principal
from .batch import validate_batch
from .job_units import checked_titles
from .model import Job, _refresh_progress
from .worker import planned_units

__all__ = ["new_job"]


def new_job(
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
    """One submission, one job: the fields it names, and the units they expand to."""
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
    return job
