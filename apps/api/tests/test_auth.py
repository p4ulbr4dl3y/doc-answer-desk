"""Auth at the HTTP boundary: token modes, fail-closed bind and session privacy (ADR-0021)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from litestar.testing import TestClient
from ocrrag_api import AuthMode, AuthSettings, create_app
from ocrrag_core import ConfigError, Registry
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
corpus: auth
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


def _registry() -> Registry:
    registry = Registry()
    registry.register_instance("connector", FakeConnector(DOCS))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    return registry


def _tokens(tmp_path: Path, *tokens: str) -> Path:
    path = tmp_path / "tokens.txt"
    path.write_text("\n".join(tokens) + "\n", encoding="utf-8")
    return path


def _client(
    tmp_path: Path,
    *,
    tokens: tuple[str, ...] = (ALICE, BOB),
    scopes: tuple[str, ...] = ("ask", "search", "ingest", "sessions:read", "sessions:write"),
) -> TestClient:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    auth = AuthSettings(
        mode="token",
        tokens_file=_tokens(tmp_path, *tokens),
        scopes=scopes,
    )
    return TestClient(
        create_app(
            spec_path=spec,
            sessions_root=tmp_path / "sessions",
            uploads_root=tmp_path / "uploads",
            jobs_root=tmp_path / "jobs",
            registry=_registry(),
            auth=auth,
        )
    )


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _ingest(client: TestClient, token: str) -> str:
    accepted = client.post("/ingest", headers=_bearer(token))
    assert accepted.status_code == 202
    job_id = accepted.json()["job_id"]
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        status = client.get(f"/jobs/{job_id}", headers=_bearer(token)).json()
        if status["state"] in {"done", "failed"}:
            assert status["state"] == "done", status["error"]
            return job_id
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} did not finish")


def test_probes_stay_open_in_token_mode(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 200
        assert client.get("/v1/healthz").status_code == 200
        assert client.get("/v1/readyz").status_code == 200


def test_info_needs_a_token_when_the_server_does(tmp_path: Path) -> None:
    """`/info` names the corpus, the namespace and the plugins: a fingerprint of the
    deployment that a load balancer never asks for (F-07, ADR-0074 §2)."""
    with _client(tmp_path) as client:
        anonymous = client.get("/info")
        versioned = client.get("/v1/info")
        authenticated = client.get("/info", headers=_bearer(ALICE))

    assert anonymous.status_code == 401
    assert versioned.status_code == 401
    assert authenticated.status_code == 200
    assert authenticated.json()["corpus"] == "auth"


def test_readyz_does_not_name_the_deployment(tmp_path: Path) -> None:
    """The probe is unauthenticated, so it answers `ready` and nothing else (F-07)."""
    with _client(tmp_path) as client:
        payload = client.get("/readyz").json()

    assert payload == {"status": "ready"}


def test_missing_token_is_a_structured_401(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/ask", json={"query": "кто подписал"})

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "Unauthenticated"


def test_invalid_token_is_401_and_does_not_echo_the_secret(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/ask", json={"query": "кто подписал"}, headers=_bearer("nope"))

    assert response.status_code == 401
    assert "nope" not in response.text


def test_valid_token_reaches_the_use_case(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest(client, ALICE)
        answer = client.post("/ask", json={"query": "кто подписал"}, headers=_bearer(ALICE))
        info = client.get("/info", headers=_bearer(ALICE))

    assert answer.status_code == 200
    assert answer.json()["answer"]["citations"]
    assert ALICE not in info.text


def test_missing_scope_is_403_not_401(tmp_path: Path) -> None:
    with _client(tmp_path, scopes=("ask",)) as client:
        assert client.post("/ask", json={"query": "x"}, headers=_bearer(ALICE)).status_code == 200
        search = client.post("/search", json={"query": "x"}, headers=_bearer(ALICE))
        response = client.post("/ingest", headers=_bearer(ALICE))
        sessions = client.get("/sessions", headers=_bearer(ALICE))
        session = client.get("/sessions/s1", headers=_bearer(ALICE))
        documents = client.get("/documents", headers=_bearer(ALICE))
        sources = client.get("/sources", headers=_bearer(ALICE))
        jobs = client.get("/jobs", headers=_bearer(ALICE))
        job_stream = client.get("/jobs/stream", headers=_bearer(ALICE))
        renamed = client.patch("/sessions/s1", json={"title": "Новое"}, headers=_bearer(ALICE))
        deleted = client.delete("/sessions/s1", headers=_bearer(ALICE))
        retitled = client.patch("/documents/x", json={"title": "Новое"}, headers=_bearer(ALICE))
        me = client.get("/me", headers=_bearer(ALICE))

    assert search.status_code == 403
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "Forbidden"
    # The body must not map the permission model or echo a token-derived subject.
    assert "search" not in search.text
    assert "ingest" not in response.text
    assert "sessions:read" not in response.text
    assert "token:" not in response.text
    assert sessions.status_code == 403
    assert session.status_code == 403
    assert documents.status_code == 403
    assert sources.status_code == 403
    assert jobs.status_code == 403
    assert job_stream.status_code == 403
    assert renamed.status_code == 403
    assert deleted.status_code == 403
    assert retitled.status_code == 403
    assert retitled.json()["error"]["code"] == "Forbidden"
    # The one screen every token needs: what it is allowed to show.
    assert me.status_code == 200
    assert me.json()["scopes"] == ["ask"]


def test_a_session_is_private_to_its_owner(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest(client, ALICE)
        first = client.post(
            "/ask", json={"query": "кто подписал", "session": "s1"}, headers=_bearer(ALICE)
        )
        foreign = client.post(
            "/ask", json={"query": "а оплата?", "session": "s1"}, headers=_bearer(BOB)
        )
        alice_list = client.get("/sessions", headers=_bearer(ALICE)).json()["sessions"]
        bob_list = client.get("/sessions", headers=_bearer(BOB)).json()["sessions"]
        bob_detail = client.get("/sessions/s1", headers=_bearer(BOB))

    assert first.status_code == 200
    assert foreign.status_code == 404
    assert [item["session_id"] for item in alice_list] == ["s1"]
    assert bob_list == []
    assert bob_detail.status_code == 404
    # A 404 body must not become an oracle for the dialogue's title or messages.
    assert "кто подписал" not in bob_detail.text


def test_a_token_cannot_ingest_server_paths(tmp_path: Path) -> None:
    """`paths` names files on the host: a remote token could index and download them."""
    with _client(tmp_path) as client:
        response = client.post("/ingest", json={"paths": ["/etc/passwd"]}, headers=_bearer(ALICE))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "Forbidden"


def test_recognizing_text_needs_the_search_scope(tmp_path: Path) -> None:
    """`ingest` writes the index; it must not also grant a read of the document's text."""
    with _client(tmp_path, scopes=("ask", "ingest")) as client:
        region = client.post(
            "/documents/d/pages/0/recognize",
            json={"box": [0, 0, 1, 1]},
            headers=_bearer(ALICE),
        )
        page = client.post("/documents/d/pages/0/reread", headers=_bearer(ALICE))

    assert region.status_code == 403
    assert page.status_code == 403
    assert region.json()["error"]["code"] == "Forbidden"


def test_scan_routes_need_the_search_scope(tmp_path: Path) -> None:
    """The bytes are corpus reads: a token without `search` must not fetch them (ADR-0021)."""
    with _client(tmp_path, scopes=("ask",)) as client:
        image = client.get("/documents/d/pages/0/image", headers=_bearer(ALICE))
        raw = client.get("/documents/d/raw", headers=_bearer(ALICE))

    assert image.status_code == 403
    assert raw.status_code == 403


def test_re_reading_needs_the_ingest_scope(tmp_path: Path) -> None:
    """A re-read writes the machine's reading: it is ingest work, not a read (ADR-0044)."""
    with _client(tmp_path, scopes=("ask", "search")) as client:
        page = client.post("/documents/d/pages/0/reread", headers=_bearer(ALICE))
        document = client.post("/documents/d/reread", headers=_bearer(ALICE))

    assert page.status_code == 403
    assert document.status_code == 403
    assert page.json()["error"]["code"] == "Forbidden"


def test_off_mode_refuses_a_public_bind(tmp_path: Path) -> None:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    with pytest.raises(ConfigError, match="refuses to bind"):
        create_app(spec_path=spec, registry=_registry(), host="0.0.0.0")


def test_token_mode_requires_a_token_file(tmp_path: Path) -> None:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    with pytest.raises(ConfigError, match="OCRAG_AUTH_TOKENS_FILE"):
        create_app(spec_path=spec, registry=_registry(), auth=AuthSettings(mode="token"))


def test_an_empty_token_file_does_not_start(tmp_path: Path) -> None:
    empty = tmp_path / "empty.txt"
    empty.write_text("# only comments\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="has no tokens"):
        create_app(
            spec_path=tmp_path / "pipeline.yaml",
            registry=_registry(),
            auth=AuthSettings(mode="token", tokens_file=empty),
        )


def test_settings_read_the_environment(tmp_path: Path) -> None:
    settings = AuthSettings.from_env(
        {
            "OCRAG_AUTH": "token",
            "OCRAG_AUTH_TOKENS_FILE": str(tmp_path / "tokens.txt"),
            "OCRAG_AUTH_SCOPES": "ask, sessions:read",
        }
    )

    assert settings.mode is AuthMode.token
    assert settings.scopes == ("ask", "sessions:read")
    assert settings.tokens_file == tmp_path / "tokens.txt"


def test_an_unknown_mode_is_a_config_error() -> None:
    with pytest.raises(ConfigError, match="OCRAG_AUTH must be one of"):
        AuthSettings.from_env({"OCRAG_AUTH": "oauth"})


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/ask"),
        ("post", "/search"),
        ("post", "/ingest"),
        ("get", "/documents"),
        ("get", "/documents/x/chunks"),
        ("patch", "/documents/x"),
        ("get", "/documents/x/pages"),
        ("get", "/sources"),
        ("get", "/me"),
        ("get", "/jobs"),
        ("get", "/jobs/unknown"),
        ("get", "/sessions"),
        ("get", "/sessions/s1"),
        ("patch", "/sessions/s1"),
        ("delete", "/sessions/s1"),
        ("post", "/ask/stream"),
        ("get", "/jobs/stream"),
    ],
)
def test_every_private_route_requires_a_token(tmp_path: Path, method: str, path: str) -> None:
    """A new route is closed by default: the matrix guards the fail-closed hook."""
    with _client(tmp_path) as client:
        response = getattr(client, method)(path)

    assert response.status_code == 401


def test_a_job_is_private_to_its_owner(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        job_id = _ingest(client, ALICE)
        foreign = client.get(f"/jobs/{job_id}", headers=_bearer(BOB))
        own = client.get(f"/jobs/{job_id}", headers=_bearer(ALICE))
        foreign_list = client.get("/jobs", headers=_bearer(BOB)).json()["jobs"]
        own_list = client.get("/jobs", headers=_bearer(ALICE)).json()["jobs"]

    assert foreign.status_code == 404
    assert own.status_code == 200
    assert foreign_list == []
    assert [job["job_id"] for job in own_list] == [job_id]


def test_an_explicitly_empty_scope_list_does_not_fall_back_to_defaults() -> None:
    with pytest.raises(ConfigError, match="names no scopes"):
        AuthSettings.from_env({"OCRAG_AUTH": "token", "OCRAG_AUTH_SCOPES": ""})


def test_a_dialogue_can_only_be_renamed_or_deleted_by_its_owner(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _ingest(client, ALICE)
        client.post("/ask", json={"query": "кто подписал", "session": "s1"}, headers=_bearer(ALICE))
        foreign_rename = client.patch("/sessions/s1", json={"title": "Чужое"}, headers=_bearer(BOB))
        foreign_delete = client.delete("/sessions/s1", headers=_bearer(BOB))
        own_rename = client.patch("/sessions/s1", json={"title": "Своё"}, headers=_bearer(ALICE))
        own_delete = client.delete("/sessions/s1", headers=_bearer(ALICE))

    assert foreign_rename.status_code == 404
    assert foreign_delete.status_code == 404
    assert own_rename.status_code == 200
    assert own_rename.json()["title"] == "Своё"
    assert own_delete.status_code == 204


def test_a_write_scope_without_read_cannot_rename(tmp_path: Path) -> None:
    """Writing is not reading: a token must not learn a title by guessing an id."""
    with _client(tmp_path, scopes=("ask", "ingest", "sessions:write")) as client:
        _ingest(client, ALICE)
        created = client.post(
            "/ask", json={"query": "кто подписал", "session": "s1"}, headers=_bearer(ALICE)
        )
        listed = client.get("/sessions", headers=_bearer(ALICE))
        renamed = client.patch("/sessions/s1", json={"title": "Новое"}, headers=_bearer(ALICE))

    assert created.status_code == 200
    assert listed.status_code == 403
    assert renamed.status_code == 200


def test_the_keys_file_location_is_deployment_config(tmp_path: Path) -> None:
    """The keys file holds credentials: a deployment decides where it lives (ADR-0041)."""
    settings = AuthSettings.from_env(
        {
            "OCRAG_AUTH": "token",
            "OCRAG_AUTH_TOKENS_FILE": "tokens.txt",
            "OCRAG_KEYS_FILE": "~/k.json",
        }
    )
    assert settings.keys_file == Path("~/k.json").expanduser()
    assert AuthSettings.from_env({"OCRAG_AUTH": "token"}).keys_file.name == "keys.json"


def test_expired_bootstrap_token_is_rejected_and_audited_without_logging_secret(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    expired = "expired-bootstrap-secret"
    tokens = _tokens(
        tmp_path,
        f"{expired} expires=2020-01-01T00:00:00Z scopes=ask",
    )
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    with TestClient(
        create_app(
            spec_path=spec,
            registry=_registry(),
            auth=AuthSettings(mode="token", tokens_file=tokens),
            keys_path=tmp_path / "keys.json",
            jobs_root=tmp_path / "jobs",
        )
    ) as client:
        response = client.get("/me", headers=_bearer(expired))
    assert response.status_code == 401
    audit_line = capsys.readouterr().err
    assert "fingerprint=" in audit_line
    assert expired not in audit_line


def test_token_file_metadata_sets_token_specific_scopes(tmp_path: Path) -> None:
    credential = "scoped-bootstrap"
    tokens = _tokens(tmp_path, f"{credential} scopes=ask,search expires=2099-01-01T00:00:00Z")
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    with TestClient(
        create_app(
            spec_path=spec,
            registry=_registry(),
            auth=AuthSettings(mode="token", tokens_file=tokens),
            keys_path=tmp_path / "keys.json",
            jobs_root=tmp_path / "jobs",
        )
    ) as client:
        assert client.get("/me", headers=_bearer(credential)).json()["scopes"] == ["ask", "search"]


def test_browser_refresh_requires_csrf_and_sets_http_only_cookie(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        csrf_response = client.get("/v1/auth/csrf")
        csrf = csrf_response.json()["csrf_token"]
        refused = client.post("/v1/auth/refresh", headers={"X-Ocrrag-CSRF": "wrong"})
        accepted = client.post(
            "/v1/auth/refresh",
            headers={"X-Ocrrag-CSRF": csrf, **_bearer(ALICE)},
        )
        restored = client.post("/v1/auth/refresh", headers={"X-Ocrrag-CSRF": csrf})

    assert refused.status_code == 401
    assert accepted.status_code == 200
    assert accepted.json()["access_token"] == ALICE
    assert any(
        "ocrrag.refresh" in value and "HttpOnly" in value
        for value in accepted.headers.get_list("set-cookie")
    )
    assert restored.status_code == 200
    assert restored.json()["access_token"] == ALICE


def test_batch_routes_require_ingest_scope(tmp_path: Path) -> None:
    with _client(tmp_path, scopes=("search",)) as client:
        headers = _bearer(ALICE)
        batch = client.post(
            "/v1/documents/batch",
            headers=headers,
            json={"action": "delete", "document_ids": ["x"]},
        )
        upload = client.post(
            "/v1/documents/uploads",
            headers=headers,
            data={"titles": '[""]'},
            files=[("files", ("x.pdf", b"%PDF-1 fake", "application/pdf"))],
        )
        assert batch.status_code == 403
        assert upload.status_code == 403
        assert not list((tmp_path / "uploads").rglob("*.pdf"))


def test_foreign_session_cannot_be_deleted_or_renamed_even_with_write_scope(tmp_path: Path) -> None:
    """A reviewer must not gain control of a participant's dialogue through session rights."""
    with _client(tmp_path) as client:
        created = client.post(
            "/v1/ask",
            json={"query": "private question", "session": "s1"},
            headers=_bearer(ALICE),
        )
        assert created.status_code == 200
        renamed = client.patch("/v1/sessions/s1", json={"title": "changed"}, headers=_bearer(BOB))
        deleted = client.delete("/v1/sessions/s1", headers=_bearer(BOB))
        original = client.get("/v1/sessions/s1", headers=_bearer(ALICE))

    assert renamed.status_code == deleted.status_code == 404
    assert "private question" not in renamed.text
    assert "private question" not in deleted.text
    assert original.status_code == 200
    assert original.json()["messages"][0]["text"] == "private question"


@pytest.mark.integration
@pytest.mark.postgres
def test_feedback_reviewer_access_and_session_deletion(tmp_path: Path, monkeypatch) -> None:
    """A reviewer sees only submitted context, and deleting the session removes it."""
    import os
    import uuid

    import psycopg

    dsn = os.environ.get("OCRAG_SESSION_PG_DSN")
    if not dsn:
        pytest.skip("set OCRAG_SESSION_PG_DSN to test Postgres feedback")
    monkeypatch.setenv("OCRAG_SESSIONS_BACKEND", "pg")
    monkeypatch.setenv("OCRAG_SESSIONS_DSN", dsn)
    sid = "api-feedback-" + uuid.uuid4().hex
    tokens = (f"{ALICE} scopes=ask,sessions:read,sessions:write", f"{BOB} scopes=ask,feedback:read")
    try:
        with _client(tmp_path, tokens=tokens) as client:
            asked = client.post(
                "/v1/ask",
                json={"query": "private question", "session": sid},
                headers=_bearer(ALICE),
            )
            assert asked.status_code == 200, asked.text
            seq = asked.json()["message_seq"]
            started = client.get(f"/v1/sessions/{sid}", headers=_bearer(ALICE)).json()["session"][
                "started_at"
            ]
            path = f"/v1/feedback/{sid}/{seq}"
            missing_consent = client.put(
                path,
                json={"rating": "helpful", "session_started_at": started},
                headers=_bearer(ALICE),
            )
            assert missing_consent.status_code == 400
            wrong_user = client.put(
                path,
                json={"rating": "helpful", "consent": True, "session_started_at": started},
                headers=_bearer(BOB),
            )
            assert wrong_user.status_code == 404
            submitted = client.put(
                path,
                json={
                    "rating": "problem",
                    "reason": "answer",
                    "comment": "wrong",
                    "consent": True,
                    "session_started_at": started,
                },
                headers=_bearer(ALICE),
            )
            assert submitted.status_code == 200, submitted.text
            assert client.get("/v1/feedback", headers=_bearer(ALICE)).status_code == 403
            assert client.get(f"/v1/sessions/{sid}", headers=_bearer(BOB)).status_code == 403
            page = client.get("/v1/feedback", headers=_bearer(BOB))
            assert page.status_code == 200
            assert page.headers["cache-control"] == "no-store"
            found = [item for item in page.json()["items"] if item["id"] == submitted.json()["id"]]
            assert len(found) == 1
            assert found[0]["context"]["question"] == "private question"
            assert client.delete(f"/v1/sessions/{sid}", headers=_bearer(ALICE)).status_code == 204
            page = client.get("/v1/feedback", headers=_bearer(BOB)).json()
            assert all(item["id"] != submitted.json()["id"] for item in page["items"])
    finally:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute("DELETE FROM sessions WHERE session_id = %s", (sid,))


def test_feedback_is_unavailable_without_postgres_and_checks_scopes_first(tmp_path: Path) -> None:
    with _client(tmp_path, scopes=("ask",)) as client:
        available = client.get("/v1/feedback/availability", headers=_bearer(ALICE))
        reviewer = client.get("/v1/feedback", headers=_bearer(ALICE))
        put = client.put(
            "/v1/feedback/s1/2",
            json={"session_started_at": "time", "rating": "helpful", "consent": True},
            headers=_bearer(ALICE),
        )
    assert available.json() == {"available": False}
    assert reviewer.status_code == 403
    assert put.status_code == 503


@pytest.mark.integration
@pytest.mark.postgres
def test_error_report_consent_access_and_deletion(tmp_path: Path, monkeypatch) -> None:
    import os

    dsn = os.environ.get("OCRAG_SESSION_PG_DSN")
    if not dsn:
        pytest.skip("set OCRAG_SESSION_PG_DSN to test Postgres error reports")
    monkeypatch.setenv("OCRAG_SESSIONS_BACKEND", "pg")
    monkeypatch.setenv("OCRAG_SESSIONS_DSN", dsn)
    tokens = (f"{ALICE} scopes=ask", f"{BOB} scopes=feedback:read")
    with _client(tmp_path, tokens=tokens) as client:
        body = {
            "category": "server",
            "status": 503,
            "request_id": "1234567890abcdef",
            "comment": "не работает",
        }
        assert (
            client.post("/v1/error-reports", json=body, headers=_bearer(ALICE)).status_code == 400
        )
        assert (
            client.post(
                "/v1/error-reports", json={**body, "consent": 1}, headers=_bearer(ALICE)
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/v1/error-reports",
                json={**body, "consent": True, "question": "secret"},
                headers=_bearer(ALICE),
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/v1/error-reports", json={**body, "consent": True}, headers=_bearer(BOB)
            ).status_code
            == 403
        )
        assert client.post("/v1/error-reports", json={**body, "consent": True}).status_code == 401
        report = client.post(
            "/v1/error-reports", json={**body, "consent": True}, headers=_bearer(ALICE)
        )
        assert report.status_code == 201, report.text
        assert report.headers["cache-control"] == "no-store"
        report_id = report.json()["id"]
        try:
            assert client.get("/v1/error-reports", headers=_bearer(ALICE)).status_code == 403
            assert (
                client.delete(f"/v1/error-reports/{report_id}", headers=_bearer(ALICE)).status_code
                == 403
            )
            page = client.get("/v1/error-reports", headers=_bearer(BOB))
            assert page.status_code == 200
            assert (
                next(item for item in page.json()["items"] if item["id"] == report_id)["comment"]
                == "не работает"
            )
        finally:
            assert (
                client.delete(f"/v1/error-reports/{report_id}", headers=_bearer(BOB)).status_code
                == 204
            )
        assert all(
            item["id"] != report_id
            for item in client.get("/v1/error-reports", headers=_bearer(BOB)).json()["items"]
        )


def test_error_report_requires_scope_before_storage(tmp_path: Path) -> None:
    with _client(tmp_path, scopes=("search",)) as client:
        body = {"category": "client", "consent": True}
        assert (
            client.post("/v1/error-reports", json=body, headers=_bearer(ALICE)).status_code == 403
        )
        assert client.get("/v1/error-reports", headers=_bearer(ALICE)).status_code == 403
        assert client.delete("/v1/error-reports/1", headers=_bearer(ALICE)).status_code == 403
