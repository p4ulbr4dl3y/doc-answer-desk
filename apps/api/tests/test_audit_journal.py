"""The operations journal over HTTP: every operation leaves a row (F-13, test 19).

The middleware writes the row, so no route can forget to report itself; `GET /audit`
reads them back newest-first under `keys:admin`, while `GET /keys/audit` keeps its own
shape for the clients that read key events.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from litestar.testing import TestClient
from ocrrag_api import AuthSettings, create_app
from ocrrag_api.audit import _match
from ocrrag_core import Registry
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_services.audit import AuditEntry, AuditFailure

SPEC = """
version: "2"
corpus: audit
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
ROOT = "root-token"
SCOPES = ("ask", "search", "ingest", "sessions:read", "sessions:write", "keys:admin")


def _client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("OCRAG_AUDIT_FILE", str(tmp_path / "operations.jsonl"))
    monkeypatch.setenv("OCRAG_KEYS_FILE", str(tmp_path / "keys.json"))
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    (tmp_path / "tokens.txt").write_text(ROOT + "\n", encoding="utf-8")
    registry = Registry()
    registry.register_instance("connector", FakeConnector(DOCS))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    auth = AuthSettings(mode="token", tokens_file=tmp_path / "tokens.txt", scopes=SCOPES)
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
            auth=auth,
        )
    )


def _bearer() -> dict[str, str]:
    return {"Authorization": f"Bearer {ROOT}"}


def _wait_for_job(client: TestClient, job_id: str, timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = client.get(f"/v1/jobs/{job_id}", headers=_bearer()).json()
        if status["state"] in {"done", "partial", "failed", "cancelled"}:
            return status
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish: {status}")


def _audit(client: TestClient, **params: object) -> list[dict]:
    response = client.get("/v1/audit", headers=_bearer(), params=params)  # type: ignore[arg-type]
    assert response.status_code == 200, response.text
    assert response.headers.get("x-request-id"), "every reply carries X-Request-Id"
    return response.json()["events"]


def test_ingest_and_delete_leave_audit_rows_with_request_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client(tmp_path, monkeypatch) as client:
        upload = client.post(
            "/v1/documents",
            files={"file": ("act.txt", b"act content", "text/plain")},
            headers={**_bearer(), "X-Request-Id": "upload-1"},
        )
        assert upload.status_code == 202, upload.text
        assert upload.headers["x-request-id"] == "upload-1"
        status = _wait_for_job(client, upload.json()["job_id"])
        assert status["state"] == "done", status
        document_id = status["documents"][0]["document_id"]

        delete = client.delete(f"/v1/documents/{document_id}", headers=_bearer())
        assert delete.status_code == 200, delete.text

        events = _audit(client, limit=50)
        by_action = {event["action"]: event for event in events}
        assert by_action["ingest"]["request_id"] == "upload-1"
        assert by_action["ingest"]["scope"] == "ingest"
        assert by_action["ingest"]["status"] == 202
        assert by_action["delete"]["resource"].startswith(document_id)
        assert by_action["delete"]["status"] == 200
        for event in events:
            assert event["request_id"], "every row carries its request id"
            assert event["subject"], "every row names its subject"
            assert "content" not in event["resource"], "identifiers only, never content"


def test_reads_search_and_ask_are_journaled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client(tmp_path, monkeypatch) as client:
        upload = client.post(
            "/v1/documents",
            files={"file": ("act.txt", b"act content", "text/plain")},
            headers=_bearer(),
        )
        assert upload.status_code == 202, upload.text
        status = _wait_for_job(client, upload.json()["job_id"])
        document_id = status["documents"][0]["document_id"]
        headers = {**_bearer(), "X-Request-Id": "read-9"}

        assert client.get("/v1/documents", headers=headers).status_code == 200
        assert client.get(f"/v1/documents/{document_id}/chunks", headers=headers).status_code == 200
        assert client.get(f"/v1/documents/{document_id}/pages", headers=headers).status_code == 200
        assert client.post("/v1/search", json={"query": "акт"}, headers=headers).status_code == 200
        assert (
            client.post("/v1/ask", json={"query": "кто подписал"}, headers=headers).status_code
            == 200
        )

        mine = _audit(client, request_id="read-9", limit=50)
        actions = {event["action"] for event in mine}
        assert {"read_document", "read_pages", "search", "ask"} <= actions
        assert {event["request_id"] for event in mine} == {"read-9"}
        assert all(event["status"] == 200 for event in mine)


def test_key_operations_are_journaled_and_keys_audit_keeps_its_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client(tmp_path, monkeypatch) as client:
        created = client.post(
            "/v1/keys", json={"name": "audited", "scopes": ["ask"]}, headers=_bearer()
        )
        assert created.status_code == 201, created.text
        key_id = created.json()["key"]["id"]

        events = _audit(client, action="key_create", limit=10)
        assert events, "the key mutation reached the operations journal"
        assert events[0]["scope"] == "keys:admin"
        assert events[0]["resource"] == "", "the id is minted server-side, not in the path"
        assert events[0]["key_id"] is None, "a token-file subject is not a key id"

        revoked = client.delete(f"/v1/keys/{key_id}", headers=_bearer())
        assert revoked.status_code == 204, revoked.text
        gone = _audit(client, action="key_revoke", limit=10)
        assert gone
        assert gone[0]["resource"] == key_id

        legacy = client.get("/v1/keys/audit", headers=_bearer())
        assert legacy.status_code == 200, legacy.text
        (entry,) = [
            event
            for event in legacy.json()["events"]
            if event["key_id"] == key_id and event["action"] == "create"
        ]
        assert set(entry) == {"at", "actor", "action", "key_id", "name", "detail"}
        assert "request_id" not in entry, "the legacy shape is untouched"


def test_unauthorized_answer_still_carries_request_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client(tmp_path, monkeypatch) as client:
        refused = client.get("/v1/documents", headers={"Authorization": "Bearer wrong"})
        assert refused.status_code == 401
        assert refused.headers.get("x-request-id"), "refusals are traceable too"


class _RefusingJournal:
    """Profile B with its database gone: every write raises, as `PgAuditStore` does."""

    def __init__(self) -> None:
        self.attempts = 0

    async def append(self, entry: AuditEntry) -> None:
        self.attempts += 1
        raise AuditFailure("operations journal write failed: OperationalError")

    async def list(self, **_: object) -> list[AuditEntry]:
        return []

    async def aclose(self) -> None:
        return None


def test_a_refused_audit_row_fails_the_request_before_any_byte_leaves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ADR-0074 §8, profile B: an operation the journal cannot record is not served. The
    # row used to be written after the body, so the caller already had the answer.
    with _client(tmp_path, monkeypatch) as client:
        journal = _RefusingJournal()
        client.app.state.audit = journal

        refused = client.post("/v1/search", json={"query": "акт"}, headers=_bearer())

        assert refused.status_code == 503, refused.text
        assert refused.headers["retry-after"].isdigit()
        assert refused.headers.get("x-request-id"), "the refusal is traceable"
        assert refused.json()["error"]["code"] == "AuditFailure"
        assert "hits" not in refused.text, "the answer itself is withheld"
        assert journal.attempts == 1

        # The connection survives: the next request on it is answered, not reset.
        assert client.get("/v1/healthz").status_code == 200
        # Routes the journal ignores do not depend on it.
        assert client.get("/v1/jobs", headers=_bearer()).status_code == 200
        assert journal.attempts == 1


def test_mutations_the_first_table_missed_are_journaled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client(tmp_path, monkeypatch) as client:
        headers = {**_bearer(), "X-Request-Id": "late-7"}
        client.post("/v1/jobs/nope/cancel", headers=headers)
        client.post("/v1/jobs/nope/retry", headers=headers)
        client.delete("/v1/jobs/nope/units/0", headers=headers)
        client.patch("/v1/sessions/nope", json={"title": "x"}, headers=headers)
        client.delete("/v1/sessions/nope", headers=headers)
        client.put("/v1/feedback/nope/1", json={"verdict": "up"}, headers=headers)
        client.post("/v1/error-reports", json={}, headers=headers)
        client.delete("/v1/error-reports/1", headers=headers)

        mine = _audit(client, request_id="late-7", limit=50)
        actions = {event["action"] for event in mine}
        assert actions >= {
            "job_cancel",
            "job_retry",
            "job_unit_skip",
            "session_update",
            "session_delete",
            "feedback",
            "error_report",
            "error_report_delete",
        }
        by_action = {event["action"]: event for event in mine}
        assert by_action["job_unit_skip"]["resource"] == "nope/units/0"
        assert by_action["session_delete"]["resource"] == "nope"
        # A refused or failed attempt is exactly what a journal is for.
        assert all(event["result"] == f"http-{event['status']}" for event in mine)


@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        ("GET", "/v1/documents/d1/pages/3/layout", ("search", "read_pages")),
        ("PUT", "/v1/documents/d1/pages/3/layout", ("ingest", "update_meta")),
        ("DELETE", "/v1/documents/d1/pages/3/layout", ("ingest", "update_meta")),
        ("POST", "/v1/documents/d1/pages/3/recognize", ("search", "read_pages")),
        ("POST", "/documents/d1/reread", ("ingest", "ingest")),
        ("POST", "/v1/auth/refresh", ("auth", "login")),
        ("POST", "/v1/auth/logout", ("auth", "logout")),
        # A mutating route nobody listed is journaled under its first segment.
        ("POST", "/v1/widgets/9/explode", ("widgets", "write")),
        ("GET", "/v1/audit", None),
        ("GET", "/v1/keys/audit", None),
        ("GET", "/v1/jobs", None),
    ],
)
def test_route_table_names_the_operation(
    method: str, path: str, expected: tuple[str, str] | None
) -> None:
    assert _match(method, path) == expected
