"""`POST /ask/stream` refusals happen before the stream, and failures end it in-band."""

from __future__ import annotations

import json
from pathlib import Path

from litestar.testing import TestClient
from ocrrag_api import AuthSettings, create_app
from ocrrag_core import Registry, TransientError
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
corpus: stream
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
ALICE = "alice-token"
BOB = "bob-token"
SSE_SEPARATOR = "\n\n"


class _FailingAnswerer(FakeAnswerer):
    """A model that accepts the turn and then fails, after the response has started."""

    async def answer(self, query: str, hits, opts) -> object:  # type: ignore[no-untyped-def]
        raise TransientError("model is unavailable")


def _registry(answerer: FakeAnswerer | None = None) -> Registry:
    registry = Registry()
    registry.register_instance("connector", FakeConnector(DOCS))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", answerer or FakeAnswerer())
    return registry


def _client(
    tmp_path: Path,
    *,
    answerer: FakeAnswerer | None = None,
    auth: AuthSettings | None = None,
) -> TestClient:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    return TestClient(
        create_app(
            spec_path=spec,
            sessions_root=tmp_path / "sessions",
            uploads_root=tmp_path / "uploads",
            jobs_root=tmp_path / "jobs",
            registry=_registry(answerer),
            auth=auth,
        )
    )


def _token_client(tmp_path: Path) -> TestClient:
    tokens = tmp_path / "tokens.txt"
    tokens.write_text(f"{ALICE}\n{BOB}\n", encoding="utf-8")
    return _client(
        tmp_path,
        auth=AuthSettings(mode="token", tokens_file=tokens, scopes=("ask",)),
    )


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _sse_frames(body: bytes) -> list[tuple[str, dict]]:
    text = body.decode("utf-8").replace("\r\n", "\n")
    frames: list[tuple[str, dict]] = []
    for block in text.split(SSE_SEPARATOR):
        if not block.strip():
            continue
        event = ""
        data = ""
        for line in block.split("\n"):
            name, _, value = line.partition(":")
            if name == "event":
                event = value.strip()
            elif name == "data":
                data = value.strip()
        frames.append((event, json.loads(data)))
    return frames


def _journal(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_a_blank_query_is_400_before_the_stream(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/ask/stream", json={"query": "   "})

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["error"]["code"] == "ConfigError"
    assert not (tmp_path / "sessions" / "s1.jsonl").exists()


def test_a_foreign_session_is_404_before_the_stream(tmp_path: Path) -> None:
    with _token_client(tmp_path) as client:
        own = client.post(
            "/ask/stream",
            json={"query": "кто подписал", "session": "s1"},
            headers=_bearer(ALICE),
        )
        foreign = client.post(
            "/ask/stream",
            json={"query": "а когда?", "session": "s1"},
            headers=_bearer(BOB),
        )

    assert own.status_code == 200
    assert own.headers["content-type"].startswith("text/event-stream")
    assert foreign.status_code == 404
    assert foreign.headers["content-type"].startswith("application/json")
    assert foreign.json()["error"]["code"] == "NotFound"
    assert (tmp_path / "sessions" / "s1.jsonl").exists(), "the owner's dialogue survives"


def test_a_session_from_another_namespace_is_400_before_the_stream(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    (sessions / "s1.jsonl").write_text(
        json.dumps(
            {
                "type": "session",
                "v": 2,
                "seq": 0,
                "ts": "2026-01-01T00:00:00+00:00",
                "version": 2,
                "session_id": "s1",
                "namespace": "another-index",
                "pipeline_hash": "deadbeef",
                "model": "",
                "title": "",
                "attrs": {"subject": "local"},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    with _client(tmp_path) as client:
        response = client.post("/ask/stream", json={"query": "вопрос", "session": "s1"})

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["error"]["code"] == "ConfigError"


def test_an_answerer_failure_ends_the_stream_with_an_error_and_closes_the_turn(
    tmp_path: Path,
) -> None:
    with (
        _client(tmp_path, answerer=_FailingAnswerer()) as client,
        client.stream(
            "POST", "/ask/stream", json={"query": "кто подписал", "session": "s1"}
        ) as response,
    ):
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        frames = _sse_frames(response.read())

    assert frames == [("error", {"code": "TransientError", "message": "model is unavailable"})]
    assert not any(name == "answer" for name, _ in frames)

    events = _journal(tmp_path / "sessions" / "s1.jsonl")
    assert [event["type"] for event in events] == ["session", "user", "assistant"]
    assert events[-1]["attrs"]["error"] == "TransientError"
    assert events[-1]["attrs"]["message"] == "model is unavailable"


def test_stream_identity_is_the_recorded_message(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/ask/stream", json={"query": "same question", "session": "s1"})
    assert response.status_code == 200
    answer = next(payload for event, payload in _sse_frames(response.content) if event == "answer")
    events = _journal(tmp_path / "sessions" / "s1.jsonl")
    assert any(e["seq"] == answer["question_seq"] and e["type"] == "user" for e in events)
    assert any(e["seq"] == answer["message_seq"] and e["type"] == "assistant" for e in events)
