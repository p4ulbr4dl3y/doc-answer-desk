"""HTTP adapter: routes, async ingest jobs, sessions and error mapping."""

from __future__ import annotations

import time
from pathlib import Path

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
corpus: test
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

DOCS = {
    "act.txt": "Акт подписан директором Ивановым.\nОплата произведена.".encode(),
    "policy.txt": "Инструкция по охране труда.".encode(),
}


def _registry(docs: dict[str, bytes] | None = None) -> Registry:
    registry = Registry()
    registry.register_instance("connector", FakeConnector(DOCS if docs is None else docs))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    return registry


def _client(tmp_path: Path, docs: dict[str, bytes] | None = None) -> TestClient:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    return TestClient(
        create_app(
            spec_path=spec,
            sessions_root=tmp_path / "sessions",
            registry=_registry(docs),
        )
    )


def _wait_for_job(client: TestClient, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = client.get(f"/jobs/{job_id}").json()
        if status["state"] in {"done", "failed"}:
            return status
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} did not finish: {status}")


def test_health_and_info(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get("/readyz").json()["status"] == "ready"

        info = client.get("/info").json()
        assert info["corpus"] == "test"
        assert [stage["port"] for stage in info["stages"]] == [
            "connector",
            "ocr",
            "chunker",
            "embedder",
            "store",
            "answerer",
        ]


def test_ingest_job_feeds_ask(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        accepted = client.post("/ingest")
        assert accepted.status_code == 202
        payload = accepted.json()
        assert payload["state"] == "queued"

        status = _wait_for_job(client, payload["job_id"])
        assert status["state"] == "done", status["error"]
        assert status["total"] == 2
        assert status["processed"] == 2

        answer = client.post("/ask", json={"query": "кто подписал акт"}).json()
        assert answer["answer"]["citations"]
        assert answer["session"] is None


def test_session_history_survives_requests(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        assert client.post("/ingest").status_code == 202

        first = client.post("/ask", json={"query": "кто подписал", "session": "s1"}).json()
        assert first["session"] == "s1"
        second = client.post("/ask", json={"query": "а оплата?", "session": "s1"}).json()
        assert second["answer"]["text"]

        sessions = client.get("/sessions").json()["sessions"]
        assert [item["session_id"] for item in sessions] == ["s1"]
        assert sessions[0]["title"] == "кто подписал"


def test_ask_can_be_filtered_by_document(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        client.post("/ingest")
        answer = client.post(
            "/ask",
            json={"query": "акт", "document_ids": ["unknown-document"]},
        ).json()

    assert answer["answer"]["citations"] == []


def test_unknown_job_is_a_structured_404(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.get("/jobs/nope")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NotFound"


def test_empty_corpus_fails_the_job(tmp_path: Path) -> None:
    with _client(tmp_path, docs={}) as client:
        job_id = client.post("/ingest").json()["job_id"]
        status = _wait_for_job(client, job_id)

    assert status["state"] == "failed"
    assert "no sources" in status["error"]


def test_whitespace_query_is_a_structured_400(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/ask", json={"query": "   "})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "ConfigError"


def test_search_returns_ranked_hits_without_an_answer(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        assert client.post("/ingest").status_code == 202
        response = client.post("/search", json={"query": "акт", "k": 1})

    assert response.status_code == 200
    payload = response.json()
    assert payload["namespace"]
    assert len(payload["hits"]) == 1
    hit = payload["hits"][0]
    assert hit["chunk"]["document_id"]
    assert hit["chunk"]["text"]
    assert hit["score_kind"] == "cosine"


def test_search_is_filtered_by_document(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        assert client.post("/ingest").status_code == 202
        payload = client.post(
            "/search",
            json={"query": "акт", "document_ids": ["unknown-document"]},
        ).json()

    assert payload["hits"] == []


def test_whitespace_search_query_is_a_structured_400(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/search", json={"query": "   "})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "ConfigError"


def test_search_limit_is_bounded(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/search", json={"query": "акт", "k": 51})

    assert response.status_code == 400
