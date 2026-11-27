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
from .model import AskTurn, Job, JobErrorCode, JobState, JobUnit, UnitState, classify_job_error

# Version 3 adds batch intent. Older workers must reject it, not mistake a batch for a
# whole-corpus ingest. Version 4 adds per-unit requests and the `skipped` unit state: an
# older worker would read a file its owner took back. Version 5 adds a queued turn: an
# older worker would read it as an ingest of nothing and fail it (ADR-0117). Version 6
# says what the job is in its own fields — `domain` and `kind` — instead of leaving every
# reader to infer it from the payload; the inference stays only as the check that the two
# agree (ADR-0122). Versions 1–5 remain readable (ADR-0037, ADR-0092).
JOURNAL_VERSION = 6
_UNIT_VERSIONS = (2, 3, 4, 5, JOURNAL_VERSION)
_TURN_VERSION = 5
_DOMAIN_VERSION = 6


def _dump(job: Job) -> dict[str, Any]:
    return {
        "version": JOURNAL_VERSION,
        # What the job is, written down rather than inferred: a reader that has to guess
        # from the payload is the reader that once listed a question in the document queue
        # (ADR-0122).
        "domain": job.domain.value,
        "kind": job.kind.value,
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
        "turn": _dump_turn(job.turn),
        "turn_question_seq": job.turn_question_seq,
        "turn_closed": job.turn_closed,
        "state": job.state.value,
        "total": job.total,
        "processed": job.processed,
        "current": job.current,
        "stage": job.stage,
        "cancel_requested": job.cancel_requested,
        "skip_requested": list(job.skip_requested),
        "title_requested": dict(job.title_requested),
        "error": job.error,
        "error_code": job.error_code.value,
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
                "error_code": unit.error_code.value,
                "document_id": unit.document_id,
            }
            for unit in job.units
        ],
        "documents": [report.model_dump(mode="json") for report in job.documents],
    }


def _dump_turn(turn: AskTurn | None) -> dict[str, Any] | None:
    """The work order of a turn, or nothing: an ingest journal does not grow an empty key."""
    if turn is None:
        return None
    return {
        "session_id": turn.session_id,
        "query": turn.query,
        "k": turn.k,
        "candidates": turn.candidates,
        "max_per_document": turn.max_per_document,
        "escalation": turn.escalation,
        "document_ids": list(turn.document_ids),
    }


def _load_turn(payload: dict[str, Any] | None) -> AskTurn | None:
    if not payload:
        return None
    return AskTurn(
        session_id=str(payload["session_id"]),
        query=str(payload["query"]),
        k=None if payload.get("k") is None else int(payload["k"]),
        candidates=None if payload.get("candidates") is None else int(payload["candidates"]),
        max_per_document=(
            None if payload.get("max_per_document") is None else int(payload["max_per_document"])
        ),
        escalation=payload.get("escalation") is True,
        document_ids=tuple(str(item) for item in payload.get("document_ids") or ()),
    )


def _parse_error_code(raw: object, error: str | None) -> JobErrorCode:
    if isinstance(raw, str):
        try:
            code = JobErrorCode(raw)
        except ValueError:
            code = JobErrorCode.none
        if code is not JobErrorCode.none:
            return code
    return classify_job_error(error)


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
    job = Job(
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
        turn=_load_turn(payload.get("turn")) if version >= _TURN_VERSION else None,
        turn_question_seq=int(payload.get("turn_question_seq") or 0),
        turn_closed=bool(payload.get("turn_closed")),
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
        error_code=_parse_error_code(
            payload.get("error_code"),
            None if payload.get("error") is None else str(payload["error"]),
        ),
        created_at=_time(payload["created_at"]),
        started_at=_time(payload["started_at"]) if payload.get("started_at") else None,
        finished_at=_time(payload["finished_at"]) if payload.get("finished_at") else None,
        attempts=int(payload.get("attempts") or 0),
        units=units,
        documents=[IngestReport.model_validate(item) for item in payload.get("documents", [])],
    )
    if version >= _DOMAIN_VERSION:
        _check_domain(job, payload)
    return job


def _check_domain(job: Job, payload: dict[str, Any]) -> None:
    """What the document says the job is must be what the job does (ADR-0122).

    A v6 document states `domain` and `kind`; the rest of the payload is still what a
    worker acts on, so a disagreement is a corrupt row, not a preference. Refusing to
    read it is what keeps one ledger entry from being a document and a question at once.
    """
    declared = (payload.get("domain"), payload.get("kind"))
    derived = (job.domain.value, job.kind.value)
    if declared != derived:
        raise ValueError(f"job {job.id!r} says {declared} but its payload is {derived}")


def _load_unit(payload: dict[str, Any]) -> JobUnit:
    error = None if payload.get("error") is None else str(payload["error"])
    return JobUnit(
        key=str(payload["key"]),
        label=str(payload.get("label") or payload["key"]),
        state=UnitState(payload.get("state", UnitState.pending)),
        attempts=int(payload.get("attempts") or 0),
        error=error,
        error_code=_parse_error_code(payload.get("error_code"), error),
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
