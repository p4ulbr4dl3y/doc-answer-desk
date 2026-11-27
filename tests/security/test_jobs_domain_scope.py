"""F-30: the queue scope reads documents, not somebody's answer (ADR-0121).

A turn is a job, so it lives in the same ledger. Before the domains, `GET /v1/jobs` listed
it and `POST /v1/jobs/{id}/cancel` stopped it — a token that may upload a file could stop
an answer in a dialogue it cannot read. Each assertion here fails when the control is
reverted: the list carries the turn, the id stops answering `404`, the cancel succeeds.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path

import pytest
from litestar.testing import TestClient
from ocrrag_api import AuthSettings, create_app
from ocrrag_core import Registry
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_services import Principal
from ocrrag_services.jobs import JobDomain, JobState

SPEC = """
version: "2"
corpus: security
corpus_version: v1
options:
  chunk: {min_tokens: 1}
stages:
  - {port: connector, plugin: fake}
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""

DOCS = {"act.txt": "Акт подписан директором Ивановым.".encode()}
READER = "reader-token"
ASKER = "asker-token"
TOKENS = f"{READER} scopes=ingest,sessions:read\n{ASKER} scopes=ask,sessions:read\n"


def _client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("OCRAG_AUDIT_FILE", str(tmp_path / "operations.jsonl"))
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    tokens = tmp_path / "tokens.txt"
    tokens.write_text(TOKENS, encoding="utf-8")
    registry = Registry()
    registry.register_instance("connector", FakeConnector(DOCS))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    return TestClient(
        create_app(
            spec_path=spec,
            sessions_root=tmp_path / "sessions",
            uploads_root=tmp_path / "uploads",
            page_cache_root=tmp_path / "pages",
            jobs_root=tmp_path / "jobs",
            keys_path=tmp_path / "keys.json",
            layouts_path=tmp_path / "layouts.json",
            registry=registry,
            auth=AuthSettings(mode="token", tokens_file=tokens),
        )
    )


def _readable(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _queued_turn(client: TestClient) -> str:
    """Ask as the asker, through the registry: a queued turn has no id on the wire."""
    asker = Principal(
        subject="token:asker", scopes=frozenset({"ask", "sessions:read"}), kind="token"
    )
    job = client.blocking_portal.call(
        partial(
            client.app.state.jobs.submit_turn,
            asker,
            session_id="s1",
            query="кто подписал?",
        )
    )
    return job.id


def test_f30_a_queue_token_neither_sees_nor_stops_a_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client(tmp_path, monkeypatch) as client:
        turn = _queued_turn(client)
        listed = client.get("/v1/jobs", headers=_readable(READER))
        read = client.get(f"/v1/jobs/{turn}", headers=_readable(READER))
        stopped = client.post(f"/v1/jobs/{turn}/cancel", headers=_readable(READER))
        elsewhere = client.post("/v1/ask/stop", json={"session": "s1"}, headers=_readable(READER))
        after = client.blocking_portal.call(partial(client.app.state.jobs.get, turn))

    assert listed.status_code == 200
    assert all(job["kind"] != "ask" for job in listed.json()["jobs"]), "a turn is not a job here"
    assert turn not in {job["job_id"] for job in listed.json()["jobs"]}
    assert read.status_code == 404
    assert read.json()["error"]["code"] == "NotFound"
    assert stopped.status_code == 404, "the ingest scope does not stop an answer"
    assert elsewhere.status_code == 403, "stopping a turn is the `ask` scope, on its own route"
    assert after is not None
    assert after.domain is JobDomain.turn
    assert after.state is not JobState.cancelled, "the 404 was not a polite way of stopping it"
