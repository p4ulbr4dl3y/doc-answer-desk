"""Browser sign-in and sign-out are public paths, and are held to the same rules (F-23, F-25).

The guard charges a failed authentication to the caller's address, but it never sees a
public path — so `POST /auth/refresh`, the one route that checks a credential without
being authenticated, could be driven without limit. And "sign out" had no server half at
all: the tab forgot its key while the refresh cookie lived on for ninety days. Each test
here fails when its control is reverted (`docs/tasks/sec10-backend-review-fixes.md`).
"""

from __future__ import annotations

from pathlib import Path

from litestar.testing import TestClient
from ocrrag_api import AuthSettings, create_app
from ocrrag_api.auth import DEFAULT_SCOPES
from ocrrag_api.edge import EdgeSettings
from ocrrag_api.ratelimit import RateLimitSettings
from ocrrag_core import Registry
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_services.keys import KeyStoreUnavailable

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

ALICE = "alice-token"
ATTACKER = {"X-Forwarded-For": "93.184.216.34"}
SOMEONE_ELSE = {"X-Forwarded-For": "93.184.216.35"}


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _client(tmp_path: Path, monkeypatch, *, auth_per_minute: int = 2) -> TestClient:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("OCRAG_AUDIT_FILE", str(tmp_path / "operations.jsonl"))
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    tokens = tmp_path / "tokens.txt"
    tokens.write_text(ALICE + "\n", encoding="utf-8")
    registry = Registry()
    registry.register_instance("connector", FakeConnector({"a.txt": b"text"}))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    limits = RateLimitSettings(
        ask_per_minute=0,
        ingest_per_minute=0,
        read_per_minute=0,
        admin_per_minute=0,
        auth_per_minute=auth_per_minute,
    )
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
            auth=AuthSettings(
                mode="token", tokens_file=tokens, scopes=(*DEFAULT_SCOPES, "keys:admin")
            ),
            edge=EdgeSettings.from_env({"OCRAG_TRUSTED_PROXIES": "127.0.0.1"}),
            rate_limits=limits,
            rate_limit_clock=_Clock(),
        )
    )


def _csrf(client: TestClient) -> dict[str, str]:
    return {"X-Ocrrag-CSRF": client.get("/v1/auth/csrf").json()["csrf_token"]}


def _refresh(client: TestClient, token: str, origin: dict[str, str]) -> int:
    headers = {**_csrf(client), **origin, "Authorization": f"Bearer {token}"}
    return client.post("/v1/auth/refresh", headers=headers).status_code


def test_guessing_keys_through_refresh_spends_the_address_budget(
    tmp_path: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    with _client(tmp_path, monkeypatch) as client:
        assert _refresh(client, "guess-1", ATTACKER) == 401
        assert _refresh(client, "guess-2", ATTACKER) == 401
        headers = {**_csrf(client), **ATTACKER, "Authorization": "Bearer guess-3"}
        refused = client.post("/v1/auth/refresh", headers=headers)
        assert refused.status_code == 429, "a public path must not bypass the limiter"
        assert int(refused.headers["retry-after"]) >= 1
        assert refused.json()["error"]["code"] == "RateLimited"

        # The budget is the address's, shared with the guarded routes: one bucket, not two.
        guarded = client.get("/v1/documents", headers={**ATTACKER, "Authorization": "Bearer x"})
        assert guarded.status_code == 429

        # Another address is not locked out, and a correct key spends nothing.
        assert _refresh(client, ALICE, SOMEONE_ELSE) == 200
        assert _refresh(client, ALICE, SOMEONE_ELSE) == 200
        assert _refresh(client, ALICE, SOMEONE_ELSE) == 200


def test_a_refresh_without_csrf_or_credential_is_charged_too(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    with _client(tmp_path, monkeypatch) as client:
        assert client.post("/v1/auth/refresh", headers=ATTACKER).status_code == 401
        no_credential = client.post("/v1/auth/refresh", headers={**_csrf(client), **ATTACKER})
        assert no_credential.status_code == 401
        assert client.post("/v1/auth/refresh", headers=ATTACKER).status_code == 429


def test_logout_expires_the_refresh_cookie(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    with _client(tmp_path, monkeypatch) as client:
        csrf = _csrf(client)
        signed_in = client.post(
            "/v1/auth/refresh", headers={**csrf, "Authorization": f"Bearer {ALICE}"}
        )
        assert signed_in.status_code == 200, signed_in.text
        assert client.post("/v1/auth/refresh", headers=csrf).status_code == 200, (
            "the cookie alone restores the session: this is what sign-out must end"
        )

        # No bearer and no CSRF header: a tab that lost its key can still sign out.
        out = client.post("/v1/auth/logout")
        assert out.status_code == 204, out.text
        cleared = [
            value for value in out.headers.get_list("set-cookie") if "ocrrag.refresh" in value
        ]
        assert cleared, "sign-out must expire the refresh cookie"
        assert all("Max-Age=0" in value and "Path=/v1/auth" in value for value in cleared)

        assert client.post("/v1/auth/refresh", headers=_csrf(client)).status_code == 401, (
            "after sign-out a reload must not trade the cookie for the key again"
        )
        # The key was not revoked: sign-out ends the browser session, not the credential.
        again = client.get("/v1/me", headers={"Authorization": f"Bearer {ALICE}"})
        assert again.status_code == 200


def test_logout_opens_nothing_and_cannot_be_flooded(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    with _client(tmp_path, monkeypatch) as client:
        # Reaching the public path grants no principal: the guarded API stays closed.
        assert client.post("/v1/auth/logout", headers=SOMEONE_ELSE).status_code == 204
        assert client.get("/v1/documents", headers=SOMEONE_ELSE).status_code == 401
        # Only POST is a route; the path is not a general-purpose public prefix.
        assert client.get("/v1/auth/logout").status_code == 405
        assert client.post("/v1/auth/logout/extra").status_code in {401, 404}

        assert client.post("/v1/auth/logout", headers=ATTACKER).status_code == 204
        assert client.post("/v1/auth/logout", headers=ATTACKER).status_code == 204
        assert client.post("/v1/auth/logout", headers=ATTACKER).status_code == 429


def test_sign_in_and_sign_out_leave_audit_rows(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    with _client(tmp_path, monkeypatch) as client:
        assert _refresh(client, "guess", ATTACKER) == 401
        assert _refresh(client, ALICE, SOMEONE_ELSE) == 200
        assert client.post("/v1/auth/logout", headers=SOMEONE_ELSE).status_code == 204

        events = client.get(
            "/v1/audit", headers={"Authorization": f"Bearer {ALICE}"}, params={"limit": 50}
        ).json()["events"]
        seen = {(event["action"], event["status"]) for event in events}
        assert {("login", 401), ("login", 200), ("logout", 204)} <= seen
        assert all(ALICE not in str(event) for event in events), "a row never holds a key"


def test_a_keys_store_outage_closes_the_api_with_503_not_400(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    # F-24: with the keys database down, a caller is neither let in nor told its request
    # was malformed. Both doors — the guard and the public sign-in — answer 503.
    async def down(digest: str) -> None:
        raise KeyStoreUnavailable("the keys store is unavailable (OperationalError)")

    with _client(tmp_path, monkeypatch) as client:
        monkeypatch.setattr(client.app.state.keyring, "by_digest", down)
        managed = {"Authorization": "Bearer ocr_not-a-file-token"}

        guarded = client.get("/v1/documents", headers={**managed, **ATTACKER})
        assert guarded.status_code == 503, guarded.text
        assert guarded.headers["retry-after"].isdigit()
        assert guarded.json()["error"]["code"] == "KeyStoreUnavailable"

        signing_in = client.post(
            "/v1/auth/refresh", headers={**_csrf(client), **managed, **ATTACKER}
        )
        assert signing_in.status_code == 503, signing_in.text
        assert not signing_in.headers.get_list("set-cookie"), "an outage must not clear a session"

        # An outage is not a failed guess: it spent none of the address's budget.
        assert _refresh(client, "guess-1", ATTACKER) == 503
