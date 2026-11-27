"""Negative HTTP authz tests for `/v1/quality-tickets` routes (SECURITY.md §6)."""

from __future__ import annotations

import json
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

SPEC = """
version: "2"
corpus: security_quality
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

ALICE_ASK = "alice-ask-token"
BOB_ASK = "bob-ask-token"
REVIEWER_ONLY = "reviewer-only-token"
SPECIALIST_FULL = "specialist-full-token"
SPECIALIST_ASK = "specialist-ask-token"

TOKENS = "\n".join(
    [
        f"{ALICE_ASK} scopes=ask",
        f"{BOB_ASK} scopes=ask",
        f"{REVIEWER_ONLY} scopes=feedback:read",
        f"{SPECIALIST_FULL} scopes=feedback:read,ingest",
        f"{SPECIALIST_ASK} scopes=feedback:read,ask",
        "",
    ]
)


def _client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("OCRAG_AUDIT_FILE", str(tmp_path / "operations.jsonl"))
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    tokens = tmp_path / "tokens.txt"
    tokens.write_text(TOKENS, encoding="utf-8")
    registry = Registry()
    registry.register_instance("connector", FakeConnector({"a.txt": b"reg"}))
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


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_quality_tickets_enforce_authentication_and_scopes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client(tmp_path, monkeypatch) as client:
        # Unauthenticated -> 401 on every endpoint
        assert client.get("/v1/quality-tickets").status_code == 401
        assert client.post("/v1/quality-tickets", json={"question": "q"}).status_code == 401
        assert client.get("/v1/quality-tickets/export-sft").status_code == 401
        assert (
            client.post(
                "/v1/quality-tickets/sk-0001/resolve",
                json={"specialist_answer": "Ответ эксперта"},
            ).status_code
            == 401
        )

        # Reviewer without `ask` cannot submit a ticket -> 403
        assert (
            client.post(
                "/v1/quality-tickets",
                headers=_bearer(REVIEWER_ONLY),
                json={"question": "Вопрос?"},
            ).status_code
            == 403
        )

        # Alice (`ask`) submits ticket №СК-0001 -> 201
        created = client.post(
            "/v1/quality-tickets",
            headers=_bearer(ALICE_ASK),
            json={"question": "Каков лимит командировочных?", "topic": "Командировочные"},
        )
        assert created.status_code == 201
        ticket_id = created.json()["id"]

        # Alice can read her own ticket, Bob (`ask`, different subject) gets 404 (no ID leak!)
        assert (
            client.get(f"/v1/quality-tickets/{ticket_id}", headers=_bearer(ALICE_ASK)).status_code
            == 200
        )
        assert (
            client.get(f"/v1/quality-tickets/{ticket_id}", headers=_bearer(BOB_ASK)).status_code
            == 404
        )

        # Alice (`ask` only) cannot list queue, export SFT, or resolve -> 403
        assert client.get("/v1/quality-tickets", headers=_bearer(ALICE_ASK)).status_code == 403
        assert (
            client.get("/v1/quality-tickets/export-sft", headers=_bearer(ALICE_ASK)).status_code
            == 403
        )
        assert (
            client.post(
                f"/v1/quality-tickets/{ticket_id}/resolve",
                headers=_bearer(ALICE_ASK),
                json={"specialist_answer": "Попытка подмены БЗ"},
            ).status_code
            == 403
        )

        # Reviewer (`feedback:read` without `ingest`) can list, but CANNOT resolve into KB -> 403
        assert client.get("/v1/quality-tickets", headers=_bearer(REVIEWER_ONLY)).status_code == 200
        assert (
            client.post(
                f"/v1/quality-tickets/{ticket_id}/resolve",
                headers=_bearer(REVIEWER_ONLY),
                json={"specialist_answer": "Нет права ingest"},
            ).status_code
            == 403
        )

        # Specialist (`feedback:read` + `ingest`) resolves and updates KB -> 200
        res = client.post(
            f"/v1/quality-tickets/{ticket_id}/resolve",
            headers=_bearer(SPECIALIST_FULL),
            json={
                "specialist_answer": "Суточные составляют 700 руб. по РФ согласно Положению.",
                "regulation_title": "Положение о командировках",
                "section_ref": "п. 4.2",
            },
        )
        assert res.status_code == 200
        assert res.json()["status"] == "resolved"
        assert res.json()["ruling_document_id"] != ""

        sft = client.get("/v1/quality-tickets/export-sft", headers=_bearer(SPECIALIST_FULL))
        assert sft.status_code == 200
        assert "700 руб." in sft.text

        # Cache-Control: no-store protects internal tickets, emails, and rulings from caches.
        assert created.headers.get("cache-control") == "no-store"
        assert res.headers.get("cache-control") == "no-store"
        assert sft.headers.get("cache-control") == "no-store"

        # Every ticket operation lands in the operations audit journal without leaking content.
        audit_text = (tmp_path / "operations.jsonl").read_text(encoding="utf-8")
        actions = {json.loads(line)["action"] for line in audit_text.splitlines()}
        assert {
            "quality_ticket_create",
            "quality_ticket_read",
            "quality_ticket_resolve",
            "quality_ticket_export",
        }.issubset(actions)
        assert "700 руб." not in audit_text


def test_a_specialist_reads_the_tickets_dialogue_but_cannot_write_into_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """«Открыть диалог» opened the employee's chat with a live composer: the specialist could
    ask on the employee's behalf. The transcript is now read through the ticket, and the
    session stays its owner's for every write and every direct read."""
    session = "alice-dialogue-1"
    with _client(tmp_path, monkeypatch) as client:
        asked = client.post(
            "/v1/ask",
            headers=_bearer(ALICE_ASK),
            json={"query": "Каков лимит командировочных?", "session": session},
        )
        assert asked.status_code == 200
        created = client.post(
            "/v1/quality-tickets",
            headers=_bearer(ALICE_ASK),
            json={"question": "Каков лимит командировочных?", "session_id": session},
        )
        assert created.status_code == 201
        ticket_id = created.json()["id"]
        url = f"/v1/quality-tickets/{ticket_id}/dialogue"

        # Unauthenticated, another employee: nothing, and no hint the ticket exists.
        assert client.get(url).status_code == 401
        assert client.get(url, headers=_bearer(BOB_ASK)).status_code == 404

        # The specialist and the employee read the same whole transcript.
        for token in (REVIEWER_ONLY, ALICE_ASK):
            read = client.get(url, headers=_bearer(token))
            assert read.status_code == 200
            turns = read.json()
            assert turns[0] == {"role": "user", "text": "Каков лимит командировочных?"}
            assert turns[-1]["role"] == "assistant"
            assert read.headers.get("cache-control") == "no-store"

        # The session itself is not the specialist's: no direct read, no question in it.
        for token in (REVIEWER_ONLY, SPECIALIST_ASK):
            assert client.get(f"/v1/sessions/{session}", headers=_bearer(token)).status_code in {
                403,
                404,
            }
        assert (
            client.post(
                "/v1/ask", headers=_bearer(REVIEWER_ONLY), json={"query": "x", "session": session}
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/v1/ask",
                headers=_bearer(SPECIALIST_ASK),
                json={"query": "Вопрос от чужого имени", "session": session},
            ).status_code
            == 404
        )
        events = client.get(f"/v1/sessions/{session}", headers=_bearer(ALICE_ASK)).json()
        assert "Вопрос от чужого имени" not in json.dumps(events, ensure_ascii=False)


def test_quality_ticket_create_and_resolve_are_rate_limited_as_writes() -> None:
    from ocrrag_api.ratelimit import RouteClass, route_class

    assert route_class("POST", "/quality-tickets") is RouteClass.ingest
    assert route_class("POST", "/quality-tickets/sk-0001/resolve") is RouteClass.ingest
    assert route_class("GET", "/quality-tickets") is RouteClass.read
