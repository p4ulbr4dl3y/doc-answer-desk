"""Admission and one-item execution for best-effort document batches."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from ocrrag_core import ConfigError, OcrRagError

from ..policy import MAX_FILTER_DOCUMENTS
from ..use_cases.checks import _check_document_attrs
from ..use_cases.documents import adopt_heading
from ..views import DocumentNotFound
from .model import Job, JobErrorCode, JobUnit, UnitState, _describe, classify_job_error

if TYPE_CHECKING:
    from ..service import PipelineService

log = logging.getLogger(__name__)


def validate_batch(
    action: str, ids: Sequence[str], attrs: Mapping[str, str], *, other: bool
) -> None:
    if not action:
        if ids or attrs:
            raise ConfigError("batch action is required")
        return
    if action not in ("tag", "untag", "delete", "adopt_heading"):
        raise ConfigError("unknown batch action")
    if other:
        raise ConfigError("a batch job cannot name other work")
    if not ids or len(ids) > MAX_FILTER_DOCUMENTS:
        raise ConfigError(f"a batch needs 1..{MAX_FILTER_DOCUMENTS} document ids")
    if any(not item.strip() or len(item) > 128 for item in ids):
        raise ConfigError("invalid document id")
    if len(set(ids)) != len(ids):
        raise ConfigError("duplicate document ids in batch")
    _check_document_attrs(attrs)
    if action in ("delete", "adopt_heading"):
        if attrs:
            raise ConfigError(f"{action} does not accept tags")
        return
    if not attrs:
        raise ConfigError("batch tag action needs tags")
    if action == "tag" and any(not value for value in attrs.values()):
        raise ConfigError("tag values must not be empty")
    if action == "untag" and any(attrs.values()):
        raise ConfigError("untag values must be empty")


async def apply_unit(service: PipelineService, job: Job, unit: JobUnit) -> None:
    """Record a failure without hiding it or stopping the rest of the batch."""
    try:
        if job.batch_action == "delete":
            await service.delete_document(job.principal, unit.key)
        elif job.batch_action == "adopt_heading":
            await adopt_heading(service, job.principal, unit.key)
        else:
            await service.update_document_meta(job.principal, unit.key, attrs=job.batch_attrs)
    except DocumentNotFound as exc:
        unit.state = UnitState.failed
        unit.error = (
            "Document missing on retry; the previous delete may have completed before a crash."
            if job.batch_action == "delete" and unit.attempts > 1
            else _describe(exc)
        )
        unit.error_code = JobErrorCode.not_found
    except OcrRagError as exc:
        unit.state = UnitState.failed
        unit.error = _describe(exc)
        unit.error_code = classify_job_error(unit.error, exc=exc)
    except Exception as exc:
        log.exception("batch job %s failed for %s", job.id, unit.key)
        unit.state = UnitState.failed
        unit.error = f"internal error: {type(exc).__name__}"
        unit.error_code = JobErrorCode.internal
    else:
        unit.state = UnitState.done
        unit.error = None
        unit.error_code = JobErrorCode.none
