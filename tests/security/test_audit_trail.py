"""F-13 proofs: the operations journal exists, and secrets never reach the logs.

Test numbers follow the registry in `docs/plans/security.md`: 19 proves ingest and
delete leave audit rows under their `request_id`; 20 proves logs carry no token, DSN
or upload body. Each fails when the control is reverted.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import pytest
from litestar.testing import TestClient
from ocrrag_api import AuthSettings, create_app
from ocrrag_api.logging import install_redaction, redact
from ocrrag_core import Registry
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_services.keys import mint_secret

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
ROOT = "alice-token"
SCOPES = ("ask", "search", "ingest", "sessions:read", "sessions:write", "keys:admin")


def _client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("OCRAG_AUDIT_FILE", str(tmp_path / "operations.jsonl"))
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
            auth=AuthSettings(mode="token", tokens_file=tmp_path / "tokens.txt", scopes=SCOPES),
        )
    )


def _bearer() -> dict[str, str]:
    return {"Authorization": f"Bearer {ROOT}"}


def test_19_ingest_and_delete_leave_audit_rows_with_request_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F-13: ingest and delete leave journal rows; the row meets the `X-Request-Id`."""
    with _client(tmp_path, monkeypatch) as client:
        upload = client.post(
            "/v1/documents",
            files={"file": ("act.txt", b"act content", "text/plain")},
            headers={**_bearer(), "X-Request-Id": "sec-19"},
        )
        assert upload.status_code == 202, upload.text
        job_id = upload.json()["job_id"]
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            status = client.get(f"/v1/jobs/{job_id}", headers=_bearer()).json()
            if status["state"] in {"done", "partial", "failed", "cancelled"}:
                break
            time.sleep(0.02)
        assert status["state"] == "done", status
        document_id = status["documents"][0]["document_id"]

        assert client.delete(f"/v1/documents/{document_id}", headers=_bearer()).status_code == 200

        readings = client.get("/v1/audit", headers=_bearer())
        assert readings.status_code == 200, readings.text
        by_action = {event["action"]: event for event in readings.json()["events"]}
        assert by_action["ingest"]["request_id"] == "sec-19"
        assert by_action["ingest"]["result"] == "ok"
        assert by_action["delete"]["status"] == 200
        assert by_action["delete"]["request_id"], "every row carries its request id"


def test_20_logs_carry_no_token_dsn_or_upload_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """F-13: a synthetic DSN, a minted secret and the upload bytes stay out of the logs."""
    install_redaction()
    dsn = "postgresql://ocrrag_audit:top-secret-1@db:5432/ocrrag"
    assert "[REDACTED]@" in redact(f"dial {dsn}")
    assert "top-secret-1" not in redact(f"dial {dsn}")

    secret = mint_secret()
    assert secret not in redact(f"created key {secret}")

    with caplog.at_level(logging.INFO):
        logging.getLogger("ocrrag.test.security").warning("auth %s", f"Bearer {secret}")
    assert secret not in caplog.text

    marker = b"security-bytes-marker-7d2c1b"
    with _client(tmp_path, monkeypatch) as client:
        upload = client.post(
            "/v1/documents",
            files={"file": ("probe.txt", marker, "text/plain")},
            headers=_bearer(),
        )
        assert upload.status_code == 202, upload.text
    assert marker.decode() not in caplog.text
