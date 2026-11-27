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
    assert payload["version"] == JOURNAL_VERSION == 6
    assert (payload["domain"], payload["kind"]) == ("turn", "ask")
    assert _load(json.loads(json.dumps(payload))) == job

    older = {key: value for key, value in payload.items() if not key.startswith("turn")}
    older["version"] = 4
    loaded = _load(json.loads(json.dumps(older)))
    assert loaded.turn is None
    assert loaded.turn_question_seq == 0


async def test_a_v5_document_still_loads_without_the_domain_fields() -> None:
    """A document written before version 6 has no `domain`/`kind`: the reader infers them.

    Refusing an old journal would strand the queue after an upgrade; guessing wrong would
    put a question back in the document list (ADR-0122). So the inference stays — and it
    is only allowed where the fields are absent, not where they disagree.
    """
    import json

    from ocrrag_services import LOCAL_PRINCIPAL
    from ocrrag_services.jobs.journal import JOURNAL_VERSION, _dump, _load
    from ocrrag_services.jobs.model import Job

    ingest = Job(id="v5-ingest", principal=LOCAL_PRINCIPAL, paths=("/tmp/one.pdf",))
    payload = {key: value for key, value in _dump(ingest).items() if key not in ("domain", "kind")}
    payload["version"] = JOURNAL_VERSION - 1

    loaded = _load(json.loads(json.dumps(payload)))

    assert (loaded.domain.value, loaded.kind.value) == ("ingest", "paths")


async def test_a_v6_document_that_lies_about_its_domain_is_refused() -> None:
    """The two halves of a v6 document must agree; a mismatch is corruption, not a choice."""
    import json

    import pytest
    from ocrrag_services import LOCAL_PRINCIPAL
    from ocrrag_services.jobs.journal import _dump, _load
    from ocrrag_services.jobs.model import AskTurn, Job

    turn = Job(
        id="liar",
        principal=LOCAL_PRINCIPAL,
        turn=AskTurn(session_id="s1", query="что в акте?"),
    )
    payload = _dump(turn)
    payload["domain"] = "ingest"
    payload["kind"] = "upload"

    with pytest.raises(ValueError, match="says"):
        _load(json.loads(json.dumps(payload)))


async def test_a_document_from_a_newer_version_is_not_guessed() -> None:
    """A version we do not know is skipped, never read as a document (ADR-0037)."""
    import json

    import pytest
    from ocrrag_services import LOCAL_PRINCIPAL
    from ocrrag_services.jobs.journal import JOURNAL_VERSION, _dump, _load
    from ocrrag_services.jobs.model import Job

    payload = _dump(Job(id="future", principal=LOCAL_PRINCIPAL, sources=("scan",)))
    payload["version"] = JOURNAL_VERSION + 1

    with pytest.raises(ValueError, match="unsupported journal version"):
        _load(json.loads(json.dumps(payload)))
