"""Job-journal serialization and append-only deltas (PERF-04).

A running job appends one small line per state change; a full snapshot is written at
start, on compaction and when the job finishes. Recovery replays the log over the last
snapshot, so a thousand units cost a thousand short lines instead of a thousand rewrites
of the whole ledger.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from .model import Job, JobState, JobUnit

# Fields that fit in one scalar delta; units and documents travel as separate patches.
_SCALAR_FIELDS: Final[tuple[str, ...]] = (
    "state",
    "total",
    "processed",
    "current",
    "stage",
    "cancel_requested",
    "error",
    "started_at",
    "finished_at",
    "attempts",
    "turn_question_seq",
    "turn_closed",
)


def _delta(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any] | None:
    """Only what changed since the last write, so a unit costs a line, not the ledger."""
    delta: dict[str, Any] = {}
    fields = {
        key: current.get(key) for key in _SCALAR_FIELDS if previous.get(key) != current.get(key)
    }
    if fields:
        delta["fields"] = fields
    old_units = previous.get("units", [])
    new_units = current.get("units", [])
    if old_units != new_units:
        if len(new_units) >= len(old_units) and new_units[: len(old_units)] == old_units:
            delta["units_append"] = new_units[len(old_units) :]
        else:
            delta["units"] = [
                {"index": index, **unit}
                for index, (before, unit) in enumerate(zip(old_units, new_units, strict=False))
                if before != unit
            ] + [
                {"index": index, **unit}
                for index, unit in enumerate(new_units[len(old_units) :], start=len(old_units))
            ]
    old_documents = previous.get("documents", [])
    new_documents = current.get("documents", [])
    if old_documents != new_documents:
        if len(new_documents) >= len(old_documents) and (
            new_documents[: len(old_documents)] == old_documents
        ):
            delta["documents_append"] = new_documents[len(old_documents) :]
        else:
            delta["documents"] = new_documents
    return delta or None


def _replay_delta_log(payload: dict[str, Any], path: Path) -> None:
    """Apply a job's append-only deltas to its snapshot; a partial tail is dropped."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    sequence = int(payload.get("journal_seq") or 0)
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            delta = json.loads(line)
        except ValueError:
            continue
        if not isinstance(delta, dict):
            continue
        # A crash can leave a log older than the snapshot it was already folded into.
        delta_sequence = int(delta.get("seq") or 0)
        if delta_sequence <= sequence:
            continue
        sequence = delta_sequence
        payload.update(delta.get("fields", {}))
        units = payload.setdefault("units", [])
        known_units = {str(unit.get("key")) for unit in units}
        for patch in delta.get("units", []):
            index = int(patch["index"])
            if 0 <= index < len(units):
                units[index].update({key: value for key, value in patch.items() if key != "index"})
        for unit in delta.get("units_append", []):
            if str(unit.get("key")) not in known_units:
                units.append(unit)
                known_units.add(str(unit.get("key")))
        documents = payload.setdefault("documents", [])
        for document in delta.get("documents_append", []):
            if document not in documents:
                documents.append(document)
        if "documents" in delta:
            payload["documents"] = delta["documents"]
    payload["journal_seq"] = sequence


def _dump(job: Job) -> dict[str, Any]:
    from .journal import JOURNAL_VERSION

    return {
        "version": JOURNAL_VERSION,
        "id": job.id,
        "principal": job.principal.model_dump(mode="json"),
        "paths": list(job.paths),
        "sources": list(job.sources),
        "upload_id": job.upload_id,
        "upload_name": job.upload_name,
        "upload_title": job.upload_title,
        "reread_id": job.reread_id,
        "reread_label": job.reread_label,
        "reread_thorough": job.reread_thorough,
        "retry_of": job.retry_of,
        "state": job.state.value,
        "total": job.total,
        "processed": job.processed,
        "current": job.current,
        "stage": job.stage,
        "cancel_requested": job.cancel_requested,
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
    from ..principal import Principal
    from ..views import IngestReport
    from .journal import JOURNAL_VERSION
    from .model import Job, JobState

    version = payload.get("version")
    if version not in (1, JOURNAL_VERSION):
        raise ValueError(f"unsupported journal version {version!r}")
    state = JobState(payload["state"])
    units = (
        [_load_unit(item) for item in payload.get("units", [])]
        if version == JOURNAL_VERSION
        else _legacy_units(payload, state)
    )
    return Job(
        id=str(payload["id"]),
        principal=Principal.model_validate(payload["principal"]),
        paths=tuple(str(item) for item in payload.get("paths", [])),
        sources=tuple(str(item) for item in payload.get("sources", [])),
        upload_id=str(payload.get("upload_id") or ""),
        upload_name=str(payload.get("upload_name") or ""),
        upload_title=str(payload.get("upload_title") or ""),
        reread_id=str(payload.get("reread_id") or ""),
        reread_label=str(payload.get("reread_label") or ""),
        reread_thorough=payload.get("reread_thorough") is True,
        retry_of=str(payload.get("retry_of") or ""),
        state=state,
        total=None if payload.get("total") is None else int(payload["total"]),
        processed=int(payload.get("processed") or 0),
        current=str(payload.get("current") or ""),
        stage=str(payload.get("stage") or ""),
        cancel_requested=bool(payload.get("cancel_requested")),
        error=None if payload.get("error") is None else str(payload["error"]),
        created_at=_time(payload["created_at"]),
        started_at=_time(payload["started_at"]) if payload.get("started_at") else None,
        finished_at=_time(payload["finished_at"]) if payload.get("finished_at") else None,
        attempts=int(payload.get("attempts") or 0),
        units=units,
        documents=[IngestReport.model_validate(item) for item in payload.get("documents", [])],
    )


def _load_unit(payload: dict[str, Any]) -> JobUnit:
    from .model import JobUnit, UnitState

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
    from .model import JobState, JobUnit, UnitState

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
