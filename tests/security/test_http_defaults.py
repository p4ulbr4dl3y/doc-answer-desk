"""The controls a deployment gets without asking for them (docs/SECURITY.md §5).

Every test here is the proof for one line of the findings register: it fails when the
control is reverted, which is the only difference between a control and a comment.
F-05 (`docs/tasks/sec0-hardening-zeros.md`), F-07.
"""

from __future__ import annotations

from pathlib import Path

from litestar.testing import TestClient
from ocrrag_api import AuthSettings, create_app
from ocrrag_api.auth import DEFAULT_SCOPES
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
ALICE = "alice-token"


def _registry() -> Registry:
    registry = Registry()
    registry.register_instance("connector", FakeConnector(DOCS))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    return registry


def _client(tmp_path: Path, auth: AuthSettings) -> TestClient:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    return TestClient(
        create_app(
            spec_path=spec,
            sessions_root=tmp_path / "sessions",
            uploads_root=tmp_path / "uploads",
            page_cache_root=tmp_path / "pages",
            jobs_root=tmp_path / "jobs",
            keys_path=tmp_path / "keys.json",
            layouts_path=tmp_path / "layouts.json",
            registry=_registry(),
            auth=auth,
        )
    )


def _token_mode(tmp_path: Path, scopes: tuple[str, ...] | None = None) -> AuthSettings:
    tokens = tmp_path / "tokens.txt"
    tokens.write_text(ALICE + "\n", encoding="utf-8")
    values: dict[str, object] = {"mode": "token", "tokens_file": tokens}
    if scopes is not None:
        values["scopes"] = scopes
    return AuthSettings(**values)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_the_bootstrap_token_does_not_mint_keys(tmp_path: Path) -> None:
    """`tokens.txt` never expires and is read by every replica, so it is the wrong place
    to keep the right to create credentials that do (F-05, ADR-0074 §2)."""
    assert "keys:admin" not in DEFAULT_SCOPES

    with _client(tmp_path, _token_mode(tmp_path)) as client:
        me = client.get("/me", headers=_bearer(ALICE))
        created = client.post(
            "/keys",
            json={"name": "ключ из файла токенов", "scopes": ["ask"]},
            headers=_bearer(ALICE),
        )

    assert me.status_code == 200
    assert "keys:admin" not in me.json()["scopes"]
    assert created.status_code == 403
    # The refusal names neither the missing scope nor the subject (ADR-0021).
    assert "keys:admin" not in created.text
    assert ALICE not in created.text


def test_administration_stays_available_when_the_operator_asks_for_it(tmp_path: Path) -> None:
    """The old behaviour is one explicit variable away, not a code change."""
    settings = AuthSettings.from_env(
        {
            "OCRAG_AUTH": "token",
            "OCRAG_AUTH_TOKENS_FILE": str(tmp_path / "tokens.txt"),
            "OCRAG_AUTH_SCOPES": "ask, search, keys:admin",
        }
    )
    (tmp_path / "tokens.txt").write_text(ALICE + "\n", encoding="utf-8")

    assert settings.scopes == ("ask", "search", "keys:admin")

    with _client(tmp_path, settings) as client:
        created = client.post(
            "/keys",
            json={"name": "ключ администратора", "scopes": ["ask"]},
            headers=_bearer(ALICE),
        )

    assert created.status_code == 201, created.text


def test_readyz_answers_ready_and_names_nothing(tmp_path: Path) -> None:
    """The probe is unauthenticated, so it carries no fingerprint of the deployment:
    no namespace, no corpus, no plugin names (F-07)."""
    with _client(tmp_path, _token_mode(tmp_path)) as client:
        payload = client.get("/readyz").json()

    assert payload == {"status": "ready"}


def test_info_is_authenticated_in_token_mode_and_open_on_loopback(tmp_path: Path) -> None:
    """In `off` mode the bind address is the trust boundary (`check_bind`), so the
    operator view stays open; in `token` mode it is a route like any other (F-07)."""
    with _client(tmp_path, _token_mode(tmp_path)) as client:
        anonymous = client.get("/v1/info")
        authenticated = client.get("/v1/info", headers=_bearer(ALICE))

    assert anonymous.status_code == 401
    assert authenticated.status_code == 200
    assert authenticated.json()["namespace"]

    with _client(tmp_path, AuthSettings(mode="off")) as client:
        assert client.get("/info").status_code == 200
