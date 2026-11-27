"""Walking skeleton over HTTP: corpus -> ingest job -> ask -> citation.

Same reference plugins as the CLI skeleton: no model, no database, no network. The
service is exercised through the real Litestar app, so routing, job polling and error
mapping are covered, not just the use cases underneath.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from litestar.testing import TestClient
from ocrrag_api import create_app
from ocrrag_core import Registry
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)

SPEC = """
version: "2"
corpus: e2e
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


def _registry(docs: dict[str, bytes]) -> Registry:
    registry = Registry()
    registry.register_instance("connector", FakeConnector(docs))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    return registry


@pytest.mark.e2e
def test_http_corpus_to_answer_with_citation(tmp_path: Path) -> None:
    docs = {
        "act.txt": (
            "Акт приёма-передачи подписан директором Ивановым.\nОплата произведена."
        ).encode(),
        "policy.txt": "Инструкция по охране труда.".encode(),
    }
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    app = create_app(
        spec_path=spec,
        sessions_root=tmp_path / "sessions",
        # A journal left by a previous run would appear in the history this test asserts
        # on, so the job store is as private as the sessions.
        jobs_root=tmp_path / "jobs",
        registry=_registry(docs),
    )

    with TestClient(app) as client:
        accepted = client.post("/ingest")
        assert accepted.status_code == 202
        job_id = accepted.json()["job_id"]

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            job = client.get(f"/jobs/{job_id}").json()
            if job["state"] in {"done", "failed"}:
                break
            time.sleep(0.01)
        assert job["state"] == "done", job["error"]
        assert job["processed"] == 2

        documents = client.get("/documents").json()
        jobs = client.get("/jobs").json()["jobs"]
        answer = client.post("/ask", json={"query": "кто подписал акт", "session": "walk"}).json()[
            "answer"
        ]
        hits = client.post("/search", json={"query": "кто подписал акт", "k": 3}).json()["hits"]
        dialogue = client.get("/sessions/walk").json()
        citation = answer["citations"][0]
        evidence = client.get(
            f"/documents/{citation['document_id']}/chunks",
            params={"page_from": citation["page_from"], "page_to": citation["page_to"]},
        ).json()

    assert answer["citations"], "the answer must be grounded in the ingested corpus"
    assert answer["citations"][0]["document_id"]
    assert hits, "search must return the same chunks the answerer saw"
    assert hits[0]["chunk_id"] == answer["citations"][0]["chunk_id"]
    # A citation opens into the stored text: the client can show the page, not just a snippet.
    assert [chunk["chunk_id"] for chunk in evidence["chunks"]], "a citation must be readable back"
    assert evidence["document_id"] == citation["document_id"]
    assert evidence["source"] in docs
    # The dialogue written by the request is readable back over HTTP, in order.
    assert [message["role"] for message in dialogue["messages"]] == ["user", "assistant"]
    assert dialogue["messages"][1]["text"] == answer["text"]
    assert dialogue["next_before"] is None
    # The client can discover what to filter by, and the job that produced it, over HTTP.
    indexed = {item["document_id"] for item in documents["documents"]}
    assert indexed == {item["document_id"] for item in job["documents"]}
    assert [item["job_id"] for item in jobs] == [job_id]
