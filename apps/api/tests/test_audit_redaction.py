"""The root redaction filter: secrets never reach a log line (F-13, test 20).

One filter on the root logger, installed at startup: every module's records pass through
it, so a new log call is protected by construction. The tests log synthetic secrets and
read them back redacted; the upload test proves document bytes never enter the logs.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import pytest
from litestar.testing import TestClient
from ocrrag_api import create_app
from ocrrag_api.logging import (
    RedactionFilter,
    get_request_id,
    install_redaction,
    redact,
    set_request_id,
)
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

SECRET_BODY = b"unique-upload-bytes-9f8e7d6c5b4a"


def test_redact_scrubs_tokens_dsn_and_authorization() -> None:
    secret = mint_secret()
    assert redact(f"created {secret} for alice") == "created [REDACTED] for alice"
    assert redact("Authorization: Bearer abcdef123456") == "Authorization: [REDACTED]"
    dsn = "postgresql://ocrrag_audit:s3cret-pass@db:5432/ocrrag"
    assert (
        redact(f"connecting {dsn} now") == "connecting postgresql://[REDACTED]@db:5432/ocrrag now"
    )
    assert redact("login password='hunter2' failed") == "login password='[REDACTED]' failed"
    assert redact("plain line without secrets") == "plain line without secrets"


def test_filter_is_installed_once_and_stamps_request_id(caplog: pytest.LogCaptureFixture) -> None:
    install_redaction()
    install_redaction()
    assert sum(isinstance(f, RedactionFilter) for f in logging.getLogger().filters) == 1

    set_request_id("req-log-1")
    try:
        logger = logging.getLogger("ocrrag.test.redaction")
        with caplog.at_level(logging.INFO):
            logger.info("saw token %s here", mint_secret())
        records = caplog.records
    finally:
        set_request_id("-")
    assert records, "the message must be captured"
    assert records[-1].request_id == "req-log-1"
    assert "[REDACTED]" in records[-1].getMessage()
    assert get_request_id() == "-"


def test_upload_bytes_never_enter_the_logs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OCRAG_AUDIT_FILE", str(tmp_path / "operations.jsonl"))
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    registry = Registry()
    registry.register_instance("connector", FakeConnector({}))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    app = create_app(
        spec_path=spec,
        sessions_root=tmp_path / "sessions",
        uploads_root=tmp_path / "uploads",
        page_cache_root=tmp_path / "pages",
        jobs_root=tmp_path / "jobs",
        layouts_path=tmp_path / "layouts.json",
        registry=registry,
    )

    root = logging.getLogger()
    captured: list[logging.LogRecord] = []

    class _Tap(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append(record)

    tap = _Tap()
    root.addHandler(tap)
    try:
        with TestClient(app) as client:
            upload = client.post(
                "/documents",
                files={"file": ("secret.txt", SECRET_BODY, "text/plain")},
            )
            assert upload.status_code == 202, upload.text
            job_id = upload.json()["job_id"]
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                state = client.get(f"/jobs/{job_id}").json()["state"]
                if state in {"done", "partial", "failed", "cancelled"}:
                    break
                time.sleep(0.02)
    finally:
        root.removeHandler(tap)
    assert captured, "the test proves nothing without captured records"
    assert not any(SECRET_BODY.decode() in record.getMessage() for record in captured), (
        "upload bytes must never be logged"
    )


def test_request_id_header_is_echoed_or_minted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OCRAG_AUDIT_FILE", str(tmp_path / "operations.jsonl"))
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    registry = Registry()
    registry.register_instance("connector", FakeConnector({}))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    app = create_app(
        spec_path=spec,
        sessions_root=tmp_path / "sessions",
        uploads_root=tmp_path / "uploads",
        page_cache_root=tmp_path / "pages",
        jobs_root=tmp_path / "jobs",
        layouts_path=tmp_path / "layouts.json",
        registry=registry,
    )
    with TestClient(app) as client:
        echoed = client.get("/healthz", headers={"X-Request-Id": "browser-1"})
        assert echoed.headers["x-request-id"] == "browser-1"
        minted = client.get("/healthz", headers={"X-Request-Id": "not valid!!"})
        value = minted.headers["x-request-id"]
        assert len(value) == 16
        assert all(char in "0123456789abcdef" for char in value)
