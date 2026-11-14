"""The file journal against the shared ledger contract (no database, always runs)."""

from __future__ import annotations

import uuid
from pathlib import Path

from jobs_conformance import check_job_ledger
from ocrrag_services.jobs.store import FileLedger


async def test_file_ledger_conforms(tmp_path: Path) -> None:
    ledger = FileLedger(tmp_path / "jobs")
    await check_job_ledger(ledger, run=f"it-{uuid.uuid4().hex[:12]}")


async def test_a_turn_round_trips_and_an_older_version_has_no_turn(tmp_path: Path) -> None:
    """Version 5 adds a work order; a version-4 document must still load as an ingest."""
    import json

    from ocrrag_services.jobs.journal import JOURNAL_VERSION, _dump, _load
    from ocrrag_services.jobs.model import AskTurn, Job, JobState, JobUnit
    from ocrrag_services.principal import Principal

    job = Job(
        id="cafe01",
        principal=Principal(subject="alice", scopes=frozenset({"ask"}), kind="token"),
        turn=AskTurn(
            session_id="s1",
            query="что в акте?",
            k=8,
            candidates=40,
            max_per_document=3,
            escalation=True,
            document_ids=("doc-1", "doc-2"),
        ),
        turn_question_seq=1,
        state=JobState.running,
        units=[JobUnit(key="s1", label="что в акте?")],
    )
    payload = _dump(job)
    assert payload["version"] == JOURNAL_VERSION == 5
    assert _load(json.loads(json.dumps(payload))) == job

    older = {key: value for key, value in payload.items() if not key.startswith("turn")}
    older["version"] = 4
    loaded = _load(json.loads(json.dumps(older)))
    assert loaded.turn is None
    assert loaded.turn_question_seq == 0
