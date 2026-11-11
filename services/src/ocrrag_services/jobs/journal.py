"""The job journal: one JSON document per job, versioned and read defensively.

The format is published local state (ADR-0037): an unknown version is skipped, never
guessed, and a version-1 document is migrated on read without being rewritten. The
registry owns the file; this module owns the mapping between it and a `Job`, so a future
storage backend can replace one without touching the other.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ..principal import Principal
from ..views import IngestReport
from .model import Job, JobState, JobUnit, UnitState

# Version 3 adds batch intent. Older workers must reject it, not mistake a batch for a
# whole-corpus ingest. Version 4 adds per-unit requests and the `skipped` unit state: an
# older worker would read a file its owner took back. Versions 1–3 remain readable
# (ADR-0037, ADR-0092).
JOURNAL_VERSION = 4
_UNIT_VERSIONS = (2, 3, JOURNAL_VERSION)


def _dump(job: Job) -> dict[str, Any]:
    return {
        "version": JOURNAL_VERSION,
        "id": job.id,
        "principal": job.principal.model_dump(mode="json"),
        "paths": list(job.paths),
        "sources": list(job.sources),
        "source_titles": dict(job.source_titles),
        "upload_id": job.upload_id,
        "upload_name": job.upload_name,
        "upload_title": job.upload_title,
        "upload_items": [list(item) for item in job.upload_items],
        "reread_id": job.reread_id,
        "reread_label": job.reread_label,
        "reread_thorough": job.reread_thorough,
        "batch_action": job.batch_action,
        "batch_ids": list(job.batch_ids),
        "batch_labels": list(job.batch_labels),
        "batch_attrs": dict(job.batch_attrs),
        "retry_of": job.retry_of,
        "state": job.state.value,
        "total": job.total,
        "processed": job.processed,
        "current": job.current,
        "stage": job.stage,
        "cancel_requested": job.cancel_requested,
        "skip_requested": list(job.skip_requested),
        "title_requested": dict(job.title_requested),
        "error": job.error,
        "created_at": job.created_at.isoformat(),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "attempts": job.attempts,
        "units": [
            {
                "key": unit.key,
                "label": unit.label,
                "state": unit.state.value,
                "attempts": unit.attempts,
                "error": unit.error,
                "document_id": unit.document_id,
            }
            for unit in job.units
        ],
        "documents": [report.model_dump(mode="json") for report in job.documents],
    }


def _load(payload: dict[str, Any]) -> Job:
    version = payload.get("version")
    if version not in (1, *_UNIT_VERSIONS):
        raise ValueError(f"unsupported journal version {version!r}")
    state = JobState(payload["state"])
    units = (
        [_load_unit(item) for item in payload.get("units", [])]
        if version in _UNIT_VERSIONS
        else _legacy_units(payload, state)
    )
    return Job(
        id=str(payload["id"]),
        principal=Principal.model_validate(payload["principal"]),
        paths=tuple(str(item) for item in payload.get("paths", [])),
        sources=tuple(str(item) for item in payload.get("sources", [])),
        source_titles={str(k): str(v) for k, v in payload.get("source_titles", {}).items()},
        upload_id=str(payload.get("upload_id") or ""),
        upload_name=str(payload.get("upload_name") or ""),
        upload_title=str(payload.get("upload_title") or ""),
        upload_items=tuple((str(a), str(b), str(c)) for a, b, c in payload.get("upload_items", [])),
        reread_id=str(payload.get("reread_id") or ""),
        reread_label=str(payload.get("reread_label") or ""),
        reread_thorough=payload.get("reread_thorough") is True,
        batch_action=str(payload.get("batch_action") or ""),
        batch_ids=tuple(str(item) for item in payload.get("batch_ids", [])),
        batch_labels=tuple(str(item) for item in payload.get("batch_labels", [])),
        batch_attrs={str(k): str(v) for k, v in payload.get("batch_attrs", {}).items()},
        retry_of=str(payload.get("retry_of") or ""),
        state=state,
        total=None if payload.get("total") is None else int(payload["total"]),
        processed=int(payload.get("processed") or 0),
        current=str(payload.get("current") or ""),
        stage=str(payload.get("stage") or ""),
        cancel_requested=bool(payload.get("cancel_requested")),
        skip_requested=[str(key) for key in payload.get("skip_requested") or []],
        title_requested={
            str(key): str(value) for key, value in (payload.get("title_requested") or {}).items()
        },
        error=None if payload.get("error") is None else str(payload["error"]),
        created_at=_time(payload["created_at"]),
        started_at=_time(payload["started_at"]) if payload.get("started_at") else None,
        finished_at=_time(payload["finished_at"]) if payload.get("finished_at") else None,
        attempts=int(payload.get("attempts") or 0),
        units=units,
        documents=[IngestReport.model_validate(item) for item in payload.get("documents", [])],
    )


def _load_unit(payload: dict[str, Any]) -> JobUnit:
    return JobUnit(
        key=str(payload["key"]),
        label=str(payload.get("label") or payload["key"]),
        state=UnitState(payload.get("state", UnitState.pending)),
        attempts=int(payload.get("attempts") or 0),
        error=None if payload.get("error") is None else str(payload["error"]),
        document_id=str(payload.get("document_id") or ""),
    )


def _legacy_units(payload: dict[str, Any], state: JobState) -> list[JobUnit]:
    """Version 1 knew only a count; infer a ledger without inventing success.

    The old worker processed the list in order and stopped at the first failure, so the
    first `processed` entries were successful. Other entries are pending while the job can
    still move and failed once it cannot; retrying either a failed or an interrupted job
    selects the same unfinished set.
    """
    upload_id = str(payload.get("upload_id") or "")
    if upload_id:
        targets = [(upload_id, str(payload.get("upload_name") or upload_id))]
    elif payload.get("sources"):
        targets = [(str(item), str(item)) for item in payload["sources"]]
    else:
        # A `paths` entry is the argument the client sent, not the files it expanded to:
        # the old journal never recorded them. Leaving the ledger empty makes a retry
        # re-expand the directory instead of treating it as one unreadable file.
        targets = []
    processed = int(payload.get("processed") or 0)
    units: list[JobUnit] = []
    for index, (key, label) in enumerate(targets):
        if state is JobState.done or index < processed:
            units.append(JobUnit(key=key, label=label, state=UnitState.done))
        elif state in (JobState.failed, JobState.partial):
            units.append(JobUnit(key=key, label=label, state=UnitState.failed))
        else:
            units.append(JobUnit(key=key, label=label))
    return units


def _time(value: object) -> datetime:
    """A journal timestamp; a naive value is read as UTC so two jobs stay comparable."""
    parsed = datetime.fromisoformat(str(value))
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
