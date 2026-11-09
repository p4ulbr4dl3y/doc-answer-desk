"""PgKeysStore against a real Postgres: the same semantics as the JSON store's suite.

Skip policy mirrors the session-pg package: an unreachable database is skipped only when
nothing asked for one; `CI=true` or an explicit DSN turns the integration job into a
required one and an unreachable database is a failure, never a green skip. Every row the
tests create is tagged with one per-run `actor` prefix, so a developer's real rows are
never read, renamed or deleted; cleanup deletes exactly the prefix's rows.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from ocrrag_services.keys import (
    ADMIN_SCOPE,
    KeyConflict,
    KeyInvalid,
    KeyNotFound,
    digest_of,
    hint_of,
    mint_secret,
)
from ocrrag_services.keys.pg import PgKeysStore
from ocrrag_services.keys.pg_schema import import_keys_json

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

DSN = os.environ.get("OCRAG_KEYS_PG_DSN", "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag")
# One prefix per run: created_by/audit actor, so cleanup is two deletes and nothing else.
ACTOR = f"it-{uuid.uuid4().hex[:12]}"
RACE_ACTOR = f"{ACTOR}-race"
SKIP_REASON = (
    "postgres is not configured: set OCRAG_KEYS_PG_DSN or run "
    "docker compose up -d db (the compose Postgres on 127.0.0.1:55432)"
)


def _required() -> bool:
    """True when the environment promised a database: CI, or an explicit DSN."""
    return bool(os.environ.get("OCRAG_KEYS_PG_DSN")) or os.environ.get("CI", "").lower() in {
        "1",
        "true",
        "yes",
    }


def _require_postgres() -> None:
    try:
        with psycopg.connect(DSN, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except psycopg.Error as exc:
        if _required():
            pytest.fail(f"postgres is configured at {DSN} but unreachable: {exc}", pytrace=False)
        pytest.skip(f"{SKIP_REASON} ({exc})")


def _foreign_live_admins() -> int:
    """Live admin keys not created by this run; the last-admin rule protects against these too.

    The last-admin refusal is global by design, so a developer's real admin keys would
    make the exclusivity tests see a "survivor" that is not the test's own. On a shared
    development database those tests skip; on CI's fresh Postgres there are none and the
    tests run for real.
    """
    with psycopg.connect(DSN, connect_timeout=2) as conn:
        cur = conn.execute(
            "SELECT count(*) FROM keys"
            " WHERE created_by NOT LIKE %s"
            "   AND scopes @> '[\"keys:admin\"]'::jsonb"
            "   AND revoked_at IS NULL"
            "   AND (expires_at IS NULL OR expires_at > now())",
            (ACTOR + "%",),
        )
        row = cur.fetchone()
    assert row is not None
    return int(row[0])


def _clear_run_admins() -> None:
    """Drop this run's live admins so one exclusivity test cannot leak into the next.

    The last-admin rule is global by design, so an admin left behind by an earlier test
    is a real survivor: the next test would see three admins and both revokes would
    succeed. Every exclusivity test therefore starts from zero of its own admins.
    """
    with psycopg.connect(DSN, connect_timeout=2) as conn:
        conn.execute(
            "DELETE FROM audit.key_audit WHERE key_id IN ("
            " SELECT id FROM keys"
            " WHERE created_by LIKE %s AND scopes @> '[\"keys:admin\"]'::jsonb)",
            (ACTOR + "%",),
        )
        conn.execute(
            "DELETE FROM keys WHERE created_by LIKE %s AND scopes @> '[\"keys:admin\"]'::jsonb",
            (ACTOR + "%",),
        )


def _require_exclusive_admins() -> None:
    _require_postgres()
    _clear_run_admins()
    foreign = _foreign_live_admins()
    if foreign:
        pytest.skip(
            f"database has {foreign} live admin keys from elsewhere; "
            "cannot assert the last-admin rule"
        )


@pytest.fixture(scope="session")
def pg_available() -> Iterator[bool]:
    _require_postgres()
    # Production bootstraps the append-only audit schema with scripts/db_roles.sql.
    # A developer's disposable integration database gets the compatible table here.
    with psycopg.connect(DSN, connect_timeout=2, autocommit=True) as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS audit")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS audit.key_audit ("
            "id bigserial PRIMARY KEY, at timestamptz NOT NULL, actor text NOT NULL, "
            "action text NOT NULL, key_id text NOT NULL, name text NOT NULL, "
            "detail text NOT NULL DEFAULT '')"
        )
    yield True
    try:
        with psycopg.connect(DSN, connect_timeout=2, autocommit=True) as conn:
            conn.execute("DELETE FROM audit.key_audit WHERE actor LIKE %s", (ACTOR + "%",))
            conn.execute("DELETE FROM keys WHERE created_by LIKE %s", (ACTOR + "%",))
    except psycopg.Error:
        pass  # the probe already reported why there is no database to clean


@pytest.fixture
async def store(pg_available: bool) -> AsyncIterator[PgKeysStore]:
    pg = PgKeysStore(DSN)
    try:
        yield pg
    finally:
        await pg.aclose()


async def test_create_mints_a_secret_the_authenticator_can_verify(
    store: PgKeysStore,
) -> None:
    created = await store.create(name="CI probe", scopes=("ask",), expires_at=None, actor=ACTOR)
    assert created.secret.startswith("ocr_")
    assert created.key.hint == hint_of(created.secret)
    assert created.key.digest == digest_of(created.secret)
    assert created.key.created_by == ACTOR
    found = await store.by_digest(created.key.digest)
    assert found is not None
    assert found.id == created.key.id
    assert await store.by_digest(digest_of("ocr_wrong")) is None


async def test_get_unknown_key_raises_not_found(store: PgKeysStore) -> None:
    with pytest.raises(KeyNotFound):
        await store.get("no-such-key")


async def test_list_returns_the_run_keys_newest_first(store: PgKeysStore) -> None:
    a = await store.create(name=f"{ACTOR} a", scopes=("ask",), expires_at=None, actor=ACTOR)
    b = await store.create(name=f"{ACTOR} b", scopes=("ask",), expires_at=None, actor=ACTOR)
    listing = [record for record in await store.list() if record.created_by == ACTOR]
    assert {record.id for record in listing} >= {a.key.id, b.key.id}
    assert listing[0].created_at >= listing[-1].created_at


async def test_two_replicas_racing_to_revoke_the_last_two_admins_lose_cleanly(
    pg_available: bool,
) -> None:
    _require_exclusive_admins()
    left = PgKeysStore(DSN)
    right = PgKeysStore(DSN)
    try:
        a = await left.create(
            name=f"{RACE_ACTOR} admin a",
            scopes=(ADMIN_SCOPE,),
            expires_at=None,
            actor=RACE_ACTOR,
        )
        b = await right.create(
            name=f"{RACE_ACTOR} admin b",
            scopes=(ADMIN_SCOPE,),
            expires_at=None,
            actor=RACE_ACTOR,
        )
        results = await asyncio.gather(
            left.revoke(a.key.id, actor=RACE_ACTOR),
            right.revoke(b.key.id, actor=RACE_ACTOR),
            return_exceptions=True,
        )
        outcomes = sorted(type(result).__name__ for result in results)
        assert outcomes == ["KeyConflict", "KeyRecord"], outcomes
    finally:
        await left.aclose()
        await right.aclose()
        # This test runs before the admin-narrowing case; leave no live race admin behind.
        with psycopg.connect(DSN, connect_timeout=2) as conn:
            conn.execute("DELETE FROM audit.key_audit WHERE actor = %s", (RACE_ACTOR,))
            conn.execute("DELETE FROM keys WHERE created_by = %s", (RACE_ACTOR,))


async def test_narrowing_one_admin_is_allowed_until_it_would_orphan_keys(
    store: PgKeysStore,
) -> None:
    _require_exclusive_admins()
    first = await store.create(
        name=f"{ACTOR} admin 1", scopes=(ADMIN_SCOPE,), expires_at=None, actor=ACTOR
    )
    second = await store.create(
        name=f"{ACTOR} admin 2", scopes=(ADMIN_SCOPE,), expires_at=None, actor=ACTOR
    )
    narrowed = await store.update(first.key.id, actor=ACTOR, scopes=("ask",))
    assert ADMIN_SCOPE not in narrowed.scopes
    # The second admin is now the last one; demoting it must be refused.
    with pytest.raises(KeyConflict):
        await store.update(second.key.id, actor=ACTOR, scopes=("ask",))
    # Revoking the last admin is refused the same way; the first stays usable.
    with pytest.raises(KeyConflict):
        await store.revoke(second.key.id, actor=ACTOR)
    assert (await store.get(first.key.id)).is_live(datetime.now(UTC))


async def test_revoke_is_idempotent_and_audited_once(store: PgKeysStore) -> None:
    created = await store.create(
        name=f"{ACTOR} idempotent", scopes=("ask",), expires_at=None, actor=ACTOR
    )
    await store.revoke(created.key.id, actor=ACTOR)
    await store.revoke(created.key.id, actor=ACTOR)
    events = await store.audit(limit=50)
    revokes = [
        event for event in events if event.action == "revoke" and event.key_id == created.key.id
    ]
    assert len(revokes) == 1


async def test_rotate_replaces_the_secret_and_keeps_the_identity(
    store: PgKeysStore,
) -> None:
    created = await store.create(
        name=f"{ACTOR} rotate me", scopes=("ask",), expires_at=None, actor=ACTOR
    )
    rotated = await store.rotate(created.key.id, actor=ACTOR)
    assert rotated.key.id == created.key.id
    assert rotated.key.scopes == created.key.scopes
    assert rotated.key.digest != created.key.digest
    assert await store.by_digest(created.key.digest) is None
    found = await store.by_digest(rotated.key.digest)
    assert found is not None
    assert found.id == created.key.id
    await store.revoke(created.key.id, actor=ACTOR)
    with pytest.raises(KeyConflict):
        await store.rotate(created.key.id, actor=ACTOR)


async def test_touch_counts_requests_buckets_and_refusals(store: PgKeysStore) -> None:
    created = await store.create(
        name=f"{ACTOR} counters", scopes=("ask",), expires_at=None, actor=ACTOR
    )
    await store.touch(created.key.id)
    for _ in range(3):
        await store.touch(created.key.id, "searches")
    await store.touch(created.key.id, "questions")
    store.count_refusal(created.key.id)
    store.count_refusal(created.key.id)
    usage = (await store.get(created.key.id)).usage
    assert usage.requests == 5
    assert usage.searches == 3
    assert usage.questions == 1
    assert usage.refusals == 2
    assert (await store.get(created.key.id)).last_used_at is not None
    # A missing key is a quiet no-op, as in the file store.
    await store.touch("no-such-key")


async def test_stale_flags_keys_unused_for_a_month(store: PgKeysStore, pg_available: bool) -> None:
    created = await store.create(
        name=f"{ACTOR} stale", scopes=("ask",), expires_at=None, actor=ACTOR
    )
    fresh = await store.stale()
    assert all(record.id != created.key.id for record in fresh)
    with psycopg.connect(DSN, connect_timeout=2, autocommit=True) as conn:
        conn.execute(
            "UPDATE keys SET created_at = now() - interval '40 days', last_used_at = NULL"
            " WHERE id = %s",
            (created.key.id,),
        )
    stale = await store.stale()
    assert any(record.id == created.key.id for record in stale)


async def test_audit_is_newest_first(store: PgKeysStore) -> None:
    created = await store.create(
        name=f"{ACTOR} audited", scopes=("ask",), expires_at=None, actor=ACTOR
    )
    await store.update(created.key.id, actor=ACTOR, name=f"{ACTOR} audited again")
    events = await store.audit(limit=10)
    assert events[0].action == "update"
    assert any(event.action == "create" and event.key_id == created.key.id for event in events)


async def test_import_file_is_idempotent_and_preserves_the_secret(
    store: PgKeysStore, tmp_path: Path
) -> None:
    secret = mint_secret()
    old_secret = mint_secret()
    keys_json = {
        "keys": [
            {
                "id": f"{ACTOR}-import-a",
                "name": f"{ACTOR} imported a",
                "hint": hint_of(secret),
                "digest": digest_of(secret),
                "scopes": [ADMIN_SCOPE],
                "created_at": datetime.now(UTC).isoformat(),
                "created_by": ACTOR,
                "expires_at": None,
                "revoked_at": None,
                "last_used_at": None,
                "usage": {
                    "requests": 7,
                    "questions": 1,
                    "searches": 2,
                    "uploads": 0,
                    "refusals": 1,
                },
            },
            {
                "id": f"{ACTOR}-import-b",
                "name": f"{ACTOR} imported b",
                "hint": hint_of(old_secret),
                "digest": digest_of(old_secret),
                "scopes": ["ask"],
                "created_at": (datetime.now(UTC) - timedelta(days=3)).isoformat(),
                "created_by": ACTOR,
                "expires_at": None,
                "revoked_at": None,
                "last_used_at": None,
                "usage": {
                    "requests": 0,
                    "questions": 0,
                    "searches": 0,
                    "uploads": 0,
                    "refusals": 0,
                },
            },
        ]
    }
    path = tmp_path / "keys.json"
    path.write_text(json.dumps(keys_json), encoding="utf-8")

    inserted, skipped = import_keys_json(DSN, path)
    assert (inserted, skipped) == (2, 0)
    # A second import is a no-op, and digests stay verifiable.
    assert import_keys_json(DSN, path) == (0, 2)
    record = await store.by_digest(digest_of(secret))
    assert record is not None
    assert record.usage.requests == 7
    assert record.usage.searches == 2
    assert record.usage.refusals == 1


async def test_import_rejects_a_document_without_keys_list(tmp_path: Path) -> None:
    path = tmp_path / "broken.json"
    path.write_text('{"not_keys": true}', encoding="utf-8")
    with pytest.raises(KeyInvalid):
        import_keys_json(DSN, path)


def test_empty_dsn_is_refused() -> None:
    with pytest.raises(KeyInvalid):
        PgKeysStore("   ")
