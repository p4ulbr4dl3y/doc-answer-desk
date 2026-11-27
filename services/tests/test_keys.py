"""Keys as objects: minted servable secrets, their rights, their life, and the audit log.

The rules under test are the ones the feature exists for, not the shapes of the JSON:
a secret is shown once, a key carries its own scopes, revoking takes effect on the next
request, rotating does not orphan a person's history, and the last administrator cannot
lock the deployment out (ADR-0041).
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import anyio
import pytest
from litestar.testing import TestClient
from ocrrag_api import AuthSettings, create_app
from ocrrag_api.auth import KeyAuthenticator
from ocrrag_core import Registry
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_lib_fsutil import modes_enforced
from ocrrag_services.keys import AuditEvent, Bucket, KeyConflict, KeyInvalid, KeyStore
from ocrrag_services.keys.audit import AUDIT_TAIL_BYTES, read_audit_tail

# Windows has no POSIX permission bits (ACLs decide): these tests assert what the
# platform cannot hold, so they run where the modes are real.
POSIX_MODES = pytest.mark.skipif(
    not modes_enforced(), reason="POSIX permission bits are not enforced on Windows"
)

SPEC = """
version: "2"
corpus: keys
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
ADMIN_SCOPES = ("ask", "search", "ingest", "sessions:read", "sessions:write", "keys:admin")


def _registry() -> Registry:
    registry = Registry()
    registry.register_instance("connector", FakeConnector(DOCS))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    return registry


def _client(tmp_path: Path, *, root_scopes: tuple[str, ...] = ADMIN_SCOPES) -> TestClient:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    tokens = tmp_path / "tokens.txt"
    tokens.write_text(ROOT + "\n", encoding="utf-8")
    return TestClient(
        create_app(
            spec_path=spec,
            sessions_root=tmp_path / "sessions",
            uploads_root=tmp_path / "uploads",
            jobs_root=tmp_path / "jobs",
            keys_path=tmp_path / "keys.json",
            registry=_registry(),
            auth=AuthSettings(mode="token", tokens_file=tokens, scopes=root_scopes),
        )
    )


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def leaky_umask() -> Iterator[None]:
    """`open` would create a 0644 file here; the mode must come from the writer."""
    previous = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(previous)


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def _mint(
    client: TestClient,
    *,
    name: str = "Анна П.",
    scopes: tuple[str, ...] = ("search",),
    expires_at: str | None = None,
    token: str = ROOT,
) -> tuple[dict, str]:
    body: dict[str, object] = {"name": name, "scopes": list(scopes)}
    if expires_at is not None:
        body["expires_at"] = expires_at
    response = client.post("/keys", json=body, headers=_bearer(token))
    assert response.status_code == 201, response.text
    payload = response.json()
    return payload["key"], payload["secret"]


# --- who may manage keys ----------------------------------------------------


def test_a_key_without_the_admin_scope_cannot_see_the_list(tmp_path: Path) -> None:
    with _client(tmp_path, root_scopes=("ask", "search")) as client:
        assert client.get("/keys", headers=_bearer(ROOT)).status_code == 403
        assert (
            client.post(
                "/keys", json={"name": "x", "scopes": ["ask"]}, headers=_bearer(ROOT)
            ).status_code
            == 403
        )


def test_the_list_starts_empty(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.get("/keys", headers=_bearer(ROOT))
    assert response.status_code == 200
    assert response.json() == {"keys": [], "stale": 0}


def test_anonymous_callers_get_401_not_a_permission_model(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        assert client.get("/keys").status_code == 401


# --- the secret -------------------------------------------------------------


def test_the_secret_is_returned_once_and_never_again(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        key, secret = _mint(client)
        assert secret.startswith("ocr_")
        assert secret not in json.dumps(key)
        assert key["hint"] == f"{secret[:8]}…{secret[-4:]}"

        listing = client.get("/keys", headers=_bearer(ROOT)).text
        assert secret not in listing
        assert "secret" not in listing
        detail = client.get(f"/keys/{key['id']}", headers=_bearer(ROOT))
        assert detail.status_code == 200
        assert secret not in detail.text
        # There is no endpoint that reads a secret back, not even for an administrator.
        assert client.get(f"/keys/{key['id']}/secret", headers=_bearer(ROOT)).status_code == 404


def test_the_secret_is_never_written_in_readable_form(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        key, secret = _mint(client)
    raw = (tmp_path / "keys.json").read_text(encoding="utf-8")
    assert secret not in raw
    assert key["id"] in raw
    # The digest of the secret is what a lookup compares, and it is what a leak reveals.
    from hashlib import sha256

    assert sha256(secret.encode()).hexdigest() in raw


def test_a_minted_key_authenticates_as_itself(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        key, secret = _mint(client, scopes=("ask", "search"))
        me = client.get("/me", headers=_bearer(secret)).json()

    assert me["kind"] == "token"
    assert me["name"] == "Анна П."
    assert me["scopes"] == ["ask", "search"]
    assert key["scopes"] == ["ask", "search"]


def test_a_deployment_file_token_has_no_name(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        assert client.get("/me", headers=_bearer(ROOT)).json()["name"] is None


# --- rights -----------------------------------------------------------------


def test_a_key_may_only_do_what_its_scopes_say(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _, secret = _mint(client, scopes=("search",))
        assert (
            client.post("/search", json={"query": "акт"}, headers=_bearer(secret)).status_code
            == 200
        )
        refused = client.post("/ask", json={"query": "кто подписал"}, headers=_bearer(secret))
        assert refused.status_code == 403
        assert refused.json()["error"]["code"] == "Forbidden"
        assert client.post("/ingest", headers=_bearer(secret)).status_code == 403


def test_unknown_scopes_are_refused_rather_than_ignored(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post(
            "/keys", json={"name": "x", "scopes": ["ask", "root"]}, headers=_bearer(ROOT)
        )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "KeyInvalid"


def test_narrowing_the_last_administrator_is_refused(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        key, secret = _mint(client, scopes=("ask", "keys:admin"))
        response = client.patch(
            f"/keys/{key['id']}", json={"scopes": ["ask"]}, headers=_bearer(secret)
        )
    assert response.status_code == 409
    assert "keys:admin" in response.json()["error"]["message"]


def test_the_last_administrator_cannot_revoke_itself(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        key, secret = _mint(client, scopes=("ask", "keys:admin"))
        response = client.delete(f"/keys/{key['id']}", headers=_bearer(secret))
        assert response.status_code == 409
        assert client.get("/keys", headers=_bearer(secret)).status_code == 200


def test_a_second_administrator_unlocks_both(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        first, first_secret = _mint(client, name="Анна", scopes=("keys:admin",))
        _second, _ = _mint(client, name="Борис", scopes=("keys:admin",))
        assert (
            client.delete(f"/keys/{first['id']}", headers=_bearer(first_secret)).status_code == 204
        )
        assert client.get("/keys", headers=_bearer(first_secret)).status_code == 401
        assert len(client.get("/keys", headers=_bearer(ROOT)).json()["keys"]) == 2


# --- life -------------------------------------------------------------------


def test_revoking_stops_the_next_request(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        key, secret = _mint(client)
        assert client.get("/me", headers=_bearer(secret)).status_code == 200
        assert client.delete(f"/keys/{key['id']}", headers=_bearer(ROOT)).status_code == 204
        refused = client.get("/me", headers=_bearer(secret))
        assert refused.status_code == 401
        assert client.get("/me", headers=_bearer(ROOT)).status_code == 200
        revoked = client.get("/keys", headers=_bearer(ROOT)).json()["keys"][0]
        assert revoked["status"] == "revoked"
        assert revoked["revoked_at"] is not None


def test_rotating_replaces_the_secret_and_keeps_the_key(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        key, old_secret = _mint(client, scopes=("ask",))
        response = client.post(f"/keys/{key['id']}/rotate", headers=_bearer(ROOT))
        assert response.status_code == 201
        new_secret = response.json()["secret"]
        assert new_secret != old_secret
        assert response.json()["key"]["id"] == key["id"]
        assert client.get("/me", headers=_bearer(old_secret)).status_code == 401
        assert client.get("/me", headers=_bearer(new_secret)).status_code == 200


def test_an_expired_key_is_refused_and_says_so_by_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with _client(tmp_path) as client:
        key, secret = _mint(client, expires_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat())
        assert client.get("/me", headers=_bearer(secret)).status_code == 200
        status = client.get("/keys", headers=_bearer(ROOT)).json()["keys"][0]
        assert status["status"] == "active"
        assert status["expires_at"] is not None
        assert key["id"] == status["id"]

    # Age the record the way a month of production would, then reopen the store.
    payload = json.loads((tmp_path / "keys.json").read_text(encoding="utf-8"))
    payload["keys"][0]["expires_at"] = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    (tmp_path / "keys.json").write_text(json.dumps(payload), encoding="utf-8")

    with _client(tmp_path) as client:
        assert client.get("/me", headers=_bearer(secret)).status_code == 401
        aged = client.get("/keys", headers=_bearer(ROOT)).json()["keys"][0]
        assert aged["status"] == "expired"
        assert aged["usage"]["refusals"] >= 1
        assert f"key_id={key['id']}" in capsys.readouterr().err


def test_expiry_in_the_past_is_a_refusal(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post(
            "/keys",
            json={
                "name": "вчера",
                "scopes": ["ask"],
                "expires_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
            },
            headers=_bearer(ROOT),
        )
    assert response.status_code == 400
    assert "past" in response.json()["error"]["message"]


def test_expiry_cannot_be_cleared_and_names_can_change(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        key, _ = _mint(client, expires_at=(datetime.now(UTC) + timedelta(days=3)).isoformat())
        renamed = client.patch(
            f"/keys/{key['id']}", json={"name": "  Анна   Петрова "}, headers=_bearer(ROOT)
        )
        assert renamed.status_code == 200
        assert renamed.json()["name"] == "Анна Петрова"
        cleared = client.patch(
            f"/keys/{key['id']}", json={"expires_at": None}, headers=_bearer(ROOT)
        )
        assert cleared.status_code == 400
        assert cleared.json()["error"]["code"] == "KeyInvalid"
        empty = client.patch(f"/keys/{key['id']}", json={}, headers=_bearer(ROOT))
        assert empty.status_code in {400, 422}


def test_a_blank_name_is_refused(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post(
            "/keys", json={"name": "   ", "scopes": ["ask"]}, headers=_bearer(ROOT)
        )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "KeyInvalid"


# --- counting and the log ---------------------------------------------------


def test_use_is_counted_where_the_key_is_proven(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        _, secret = _mint(client, scopes=("search", "ask"))
        client.post("/search", json={"query": "акт"}, headers=_bearer(secret))
        client.post("/search", json={"query": "акт"}, headers=_bearer(secret))
        client.post("/ask", json={"query": "кто подписал"}, headers=_bearer(secret))
        client.post("/ingest", headers=_bearer(secret))  # refused: no ingest scope
        usage = client.get("/keys", headers=_bearer(ROOT)).json()["keys"][0]["usage"]

    assert usage["searches"] == 2
    assert usage["questions"] == 1
    assert usage["uploads"] == 0
    assert usage["refusals"] == 1
    assert usage["requests"] == 3


def test_the_audit_log_names_the_actor_and_the_key(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        key, _ = _mint(client, name="Анна")
        client.patch(f"/keys/{key['id']}", json={"name": "Анна П."}, headers=_bearer(ROOT))
        client.post(f"/keys/{key['id']}/rotate", headers=_bearer(ROOT))
        client.delete(f"/keys/{key['id']}", headers=_bearer(ROOT))
        events = client.get("/keys/audit", headers=_bearer(ROOT)).json()["events"]

    assert [event["action"] for event in events] == ["revoke", "rotate", "update", "create"]
    assert {event["key_id"] for event in events} == {key["id"]}
    assert all(event["actor"] for event in events)


def test_an_unknown_key_is_404(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        missing = "0" * 16
        assert client.delete(f"/keys/{missing}", headers=_bearer(ROOT)).status_code == 404
        assert (
            client.patch(f"/keys/{missing}", json={"name": "x"}, headers=_bearer(ROOT)).status_code
            == 404
        )
        assert client.get(f"/keys/{missing}", headers=_bearer(ROOT)).status_code == 404


def test_a_key_that_was_never_used_ages_from_the_day_it_was_issued(tmp_path: Path) -> None:
    """A secret handed out this morning is not "unused for thirty days" (data honesty)."""
    with _client(tmp_path) as client:
        _mint(client, name="новая")
        assert client.get("/keys", headers=_bearer(ROOT)).json()["stale"] == 0

    payload = json.loads((tmp_path / "keys.json").read_text(encoding="utf-8"))
    payload["keys"][0]["created_at"] = (datetime.now(UTC) - timedelta(days=40)).isoformat()
    (tmp_path / "keys.json").write_text(json.dumps(payload), encoding="utf-8")

    with _client(tmp_path) as client:
        assert client.get("/keys", headers=_bearer(ROOT)).json()["stale"] == 1


# --- durability -------------------------------------------------------------


def test_keys_survive_a_restart(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        key, secret = _mint(client, scopes=("search",))
    with _client(tmp_path) as client:
        listed = client.get("/keys", headers=_bearer(ROOT)).json()["keys"]
        assert [item["id"] for item in listed] == [key["id"]]
        assert (
            client.post("/search", json={"query": "акт"}, headers=_bearer(secret)).status_code
            == 200
        )


def test_a_broken_keys_file_stops_the_app_instead_of_starting_empty(tmp_path: Path) -> None:
    (tmp_path / "keys.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(KeyInvalid):
        _client(tmp_path)


# --- store-level rules ------------------------------------------------------


async def test_the_store_refuses_the_last_administrator_on_its_own(tmp_path: Path) -> None:
    store = KeyStore.open(tmp_path / "keys.json")
    created = await store.create(name="Анна", scopes=("keys:admin",), expires_at=None, actor="root")
    with pytest.raises(KeyConflict):
        await store.revoke(created.key.id, actor="root")
    with pytest.raises(KeyConflict):
        await store.update(created.key.id, scopes=("ask",), actor="root")


async def test_a_revoked_key_cannot_be_rotated(tmp_path: Path) -> None:
    store = KeyStore.open(tmp_path / "keys.json")
    first = await store.create(name="Анна", scopes=("keys:admin",), expires_at=None, actor="root")
    second = await store.create(name="Борис", scopes=("ask",), expires_at=None, actor="root")
    await store.revoke(second.key.id, actor="root")
    with pytest.raises(KeyConflict):
        await store.rotate(second.key.id, actor="root")
    assert first.key.id != second.key.id


async def test_an_expired_key_fails_authentication_directly(tmp_path: Path) -> None:
    store = KeyStore.open(tmp_path / "keys.json")
    created = await store.create(name="вчера", scopes=("ask",), expires_at=None, actor="root")
    payload = json.loads((tmp_path / "keys.json").read_text(encoding="utf-8"))
    payload["keys"][0]["expires_at"] = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    (tmp_path / "keys.json").write_text(json.dumps(payload), encoding="utf-8")
    authenticator = KeyAuthenticator(KeyStore.open(tmp_path / "keys.json"))

    class Request:
        def __init__(self) -> None:
            from types import SimpleNamespace

            self.headers = {"authorization": f"Bearer {created.secret}"}
            self.state = SimpleNamespace()

    from ocrrag_services import Unauthenticated

    with pytest.raises(Unauthenticated):
        await authenticator.authenticate(Request())


# --- concurrent writers and the event loop ----------------------------------


async def test_parallel_creates_keep_every_key(tmp_path: Path) -> None:
    """Two flushes racing must not let an older snapshot replace a newer one."""
    store = KeyStore.open(tmp_path / "keys.json")
    ids: list[str] = []

    async def mint(index: int) -> None:
        created = await store.create(
            name=f"key {index}", scopes=("ask",), expires_at=None, actor="root"
        )
        ids.append(created.key.id)

    async with anyio.create_task_group() as tasks:
        for index in range(25):
            tasks.start_soon(mint, index)
    await store.aclose()

    reopened = KeyStore.open(tmp_path / "keys.json")
    assert len(ids) == 25
    assert {record.id for record in await reopened.list()} == set(ids)
    # Every create is also one audit line: the log never loses an operation.
    assert len(await reopened.audit(limit=100)) == 25


async def test_parallel_touches_count_every_request(tmp_path: Path) -> None:
    store = KeyStore.open(tmp_path / "keys.json")
    created = await store.create(name="Анна", scopes=("ask",), expires_at=None, actor="root")

    async def hit(bucket: Bucket) -> None:
        await store.touch(created.key.id, bucket)

    async with anyio.create_task_group() as tasks:
        for _ in range(40):
            tasks.start_soon(hit, "searches")
        for _ in range(10):
            tasks.start_soon(hit, "questions")
    await store.aclose()

    reopened = KeyStore.open(tmp_path / "keys.json")
    usage = (await reopened.get(created.key.id)).usage
    assert usage.requests == 50
    assert usage.searches == 40
    assert usage.questions == 10
    assert (await reopened.get(created.key.id)).last_used_at is not None


async def test_a_slow_fsync_does_not_stall_the_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`fsync` runs in a worker thread: the loop keeps serving while the disk is busy."""
    started = anyio.Event()
    release = anyio.Event()
    real_fsync = os.fsync

    def slow_fsync(fd: int) -> None:
        anyio.from_thread.run_sync(started.set)
        anyio.from_thread.run(release.wait)
        real_fsync(fd)

    monkeypatch.setattr("ocrrag_services.keys.store.os.fsync", slow_fsync)
    store = KeyStore.open(tmp_path / "keys.json")
    ticks = 0

    async def other_work() -> None:
        nonlocal ticks
        await started.wait()
        ticks += 1
        release.set()

    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(other_work)
            await store.create(name="Анна", scopes=("ask",), expires_at=None, actor="root")

    assert ticks == 1
    assert await KeyStore.open(tmp_path / "keys.json").list()


@POSIX_MODES
async def test_the_keys_file_audit_log_and_directory_are_owner_only(
    tmp_path: Path, leaky_umask: None
) -> None:
    root = tmp_path / "ocrrag"
    store = KeyStore.open(root / "keys.json")

    await store.create(name="Анна", scopes=("ask",), expires_at=None, actor="root")

    assert _mode(root / "keys.json") == 0o600
    assert _mode(root / "audit.jsonl") == 0o600
    assert _mode(root) == 0o700


@POSIX_MODES
async def test_rewriting_a_permissive_keys_file_and_audit_tightens_them(
    tmp_path: Path, leaky_umask: None
) -> None:
    path = tmp_path / "keys.json"
    audit = tmp_path / "audit.jsonl"
    store = KeyStore.open(path)
    await store.create(name="Анна", scopes=("ask",), expires_at=None, actor="root")
    os.chmod(path, 0o644)
    os.chmod(audit, 0o644)

    await store.create(name="Борис", scopes=("search",), expires_at=None, actor="root")

    assert _mode(path) == 0o600, "an existing 0644 keys file must not stay world-readable"
    assert _mode(audit) == 0o600, "an existing 0644 audit log must not stay world-readable"


def test_the_audit_log_is_read_from_the_end_and_not_whole(tmp_path: Path) -> None:
    """Fifty events out of a log that grows forever must not cost the whole file (ADR-0070).

    The log is append-only and no route truncates it, so a read that starts at the top grows
    with the deployment. The file below is several windows long, which also puts the seek in
    the middle of a line: that fragment is not an event and must not become one.
    """
    audit = tmp_path / "audit.jsonl"
    stamp = datetime(2026, 1, 1, tzinfo=UTC)
    events = [
        AuditEvent(at=stamp, actor="root", action="revoke", key_id=f"k{index}", name="Анна")
        for index in range(2000)
    ]
    audit.write_text("".join(f"{event.model_dump_json()}\n" for event in events), encoding="utf-8")
    assert audit.stat().st_size > AUDIT_TAIL_BYTES * 2, "the window must be smaller than the file"

    newest = read_audit_tail(audit, AuditEvent, 50)

    assert len(newest) == 50
    assert [event.key_id for event in newest] == [f"k{index}" for index in range(1999, 1949, -1)]
    assert read_audit_tail(tmp_path / "missing.jsonl", AuditEvent, 50) == ()


def test_omitted_expiry_gets_the_default_ninety_day_lifetime(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        key, _ = _mint(client)
    remaining = datetime.fromisoformat(key["expires_at"].replace("Z", "+00:00")) - datetime.now(UTC)
    assert timedelta(days=89) < remaining <= timedelta(days=90)


def test_expiry_cannot_exceed_configured_maximum(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OCRAG_KEYS_MAX_TTL_DAYS", "30")
    with _client(tmp_path) as client:
        response = client.post(
            "/keys",
            json={
                "name": "слишком надолго",
                "scopes": ["ask"],
                "expires_at": (datetime.now(UTC) + timedelta(days=31)).isoformat(),
            },
            headers=_bearer(ROOT),
        )
    assert response.status_code == 400
    assert "maximum key lifetime" in response.json()["error"]["message"]


def test_info_reports_the_lifetime_a_deployment_can_actually_issue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A form reads `/info` before offering a lifetime, so the ceiling has to travel.

    Without it the browser offers the documented 90 days on a deployment configured for 30,
    and the create is refused with `KeyInvalid` — a form proposing a value the server will
    not take is the bug this answers.
    """
    monkeypatch.setenv("OCRAG_KEYS_MAX_TTL_DAYS", "30")
    with _client(tmp_path) as client:
        info = client.get("/info", headers=_bearer(ROOT)).json()

    assert info["key_ttl"] == {"default": 30, "max": 30}
