"""The queue over HTTP is a window over ingests, not over the ledger (ADR-0121).

A turn is a job because the answer outlives the connection (ADR-0117), so the ledger has
both. What these routes must not do is speak about the one they do not own: the queue
answers a turn's id exactly as it answers an id that never existed, and stopping a
question stays on `/v1/ask/stop`, where the `ask` scope lives.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path

from litestar.testing import TestClient
from ocrrag_services import LOCAL_PRINCIPAL
from ocrrag_services.jobs import JobState
from test_api import DOCS, _client


def _turn(client: TestClient) -> str:
    """Ask a question the queued way; the buffered answer has no id to hand out.

    Through the registry on the app's own loop, because the queue id of a turn is not on
    the wire: it belongs to the dialogue, and a client follows the dialogue, not the id.
    """
    registry = client.app.state.jobs
    client.post("/ask", json={"query": "кто подписал акт", "session": "s1"})
    job = client.blocking_portal.call(
        partial(
            registry.submit_turn,
            LOCAL_PRINCIPAL,
            session_id="s1",
            query="а оплата?",
        )
    )
    return job.id


def _ingest(client: TestClient) -> str:
    accepted = client.post("/ingest", json={"sources": ["act.txt"]})
    assert accepted.status_code == 202, accepted.text
    return accepted.json()["job_id"]


def test_the_queue_lists_documents_and_not_questions(tmp_path: Path) -> None:
    with _client(tmp_path, docs=DOCS) as client:
        ingest = _ingest(client)
        turn = _turn(client)
        listed = client.get("/jobs").json()["jobs"]
        asked = client.get(f"/jobs/{turn}")

    assert [job["job_id"] for job in listed] == [ingest]
    assert "ask" not in {job["kind"] for job in listed}
    assert asked.status_code == 404, "a question is not a queue entry"
    assert asked.json()["error"]["code"] == "NotFound"


def test_a_question_cannot_be_stopped_renamed_or_retried_from_the_queue(tmp_path: Path) -> None:
    """F-30: the `ingest` scope stops documents, not somebody's answer (ADR-0121)."""
    with _client(tmp_path, docs=DOCS) as client:
        turn = _turn(client)
        stopped = client.post(f"/jobs/{turn}/cancel")
        retried = client.post(f"/jobs/{turn}/retry")
        taken = client.delete(f"/jobs/{turn}/units/0")
        renamed = client.patch(f"/jobs/{turn}/units/0", json={"title": "Поздно"})
        after = client.blocking_portal.call(
            partial(client.app.state.jobs.get, turn),
        )

    assert [
        stopped.status_code,
        retried.status_code,
        taken.status_code,
        renamed.status_code,
    ] == [404, 404, 404, 404]
    assert after is not None
    assert after.state is not JobState.cancelled, "the answer was not stopped on the way"


def test_the_kind_filter_narrows_ingests_and_refuses_ask(tmp_path: Path) -> None:
    with _client(tmp_path, docs=DOCS) as client:
        ingest = _ingest(client)
        only_sources = client.get("/jobs", params={"kind": "sources"})
        other = client.get("/jobs", params={"kind": "paths"})
        asked = client.get("/jobs", params={"kind": "ask"})

    assert only_sources.status_code == 200
    assert [job["job_id"] for job in only_sources.json()["jobs"]] == [ingest]
    assert other.json()["jobs"] == []
    assert asked.status_code == 400, "`ask` is not a queue kind and is not a promise to keep"
