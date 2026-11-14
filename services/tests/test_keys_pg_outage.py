"""A keys database that does not answer is an outage, not a bad request (F-24).

`PgKeysStore` used to wrap every driver error in `KeyInvalid`, so a dropped connection
answered `400` with the driver's sentence — statement text included — as the reason, and
a client was told its valid request was malformed. These tests run without a database:
the pool is replaced by one that fails the way psycopg does, which is the only part of
Postgres the contract depends on. The behaviour against a real server is in
`test_keys_pg.py`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import psycopg
import pytest
from ocrrag_core import TransientError
from ocrrag_services.keys import KeyFailure, KeyNotFound, KeyStoreUnavailable
from ocrrag_services.keys.pg import POOL_TIMEOUT_S, PgKeysStore
from psycopg_pool import PoolTimeout

SECRET_SQL = 'relation "keys" does not exist LINE 1: SELECT id, digest FROM keys WHERE'


class _BrokenPool:
    """A pool whose every checkout fails with the given driver error."""

    def __init__(self, error: Exception) -> None:
        self._error = error

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[Any]:
        raise self._error
        yield  # pragma: no cover - makes this an async generator


class _EmptyCursor:
    async def fetchone(self) -> None:
        return None


class _EmptyConnection:
    async def execute(self, *_: object) -> _EmptyCursor:
        return _EmptyCursor()


class _EmptyPool:
    """A healthy pool over an empty table: nothing here is an outage."""

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[Any]:
        yield _EmptyConnection()


def _store(pool: object) -> PgKeysStore:
    store = PgKeysStore("postgresql://nobody@db.invalid/none")
    store._pool = pool  # type: ignore[assignment]
    store._ready = True
    return store


OPERATIONS: tuple[tuple[str, Callable[[PgKeysStore], Awaitable[object]]], ...] = (
    ("list", lambda store: store.list()),
    ("by_digest", lambda store: store.by_digest("0" * 64)),
    ("get", lambda store: store.get("abc")),
    ("stale", lambda store: store.stale()),
    ("audit", lambda store: store.audit()),
    ("create", lambda store: store.create(name="n", scopes=["ask"], expires_at=None, actor="a")),
    ("update", lambda store: store.update("abc", actor="a", name="m")),
    ("rotate", lambda store: store.rotate("abc", actor="a")),
    ("revoke", lambda store: store.revoke("abc", actor="a")),
)


@pytest.mark.parametrize(("name", "call"), OPERATIONS)
@pytest.mark.parametrize(
    "error",
    [
        psycopg.OperationalError("terminating connection due to administrator command"),
        psycopg.errors.UndefinedTable(SECRET_SQL),
        PoolTimeout("couldn't get a connection after 5.00 sec"),
        ConnectionRefusedError("connection refused"),
    ],
)
async def test_a_database_failure_is_an_outage_not_a_bad_request(
    name: str, call: Callable[[PgKeysStore], Awaitable[object]], error: Exception
) -> None:
    store = _store(_BrokenPool(error))

    with pytest.raises(KeyStoreUnavailable) as raised:
        await call(store)

    assert isinstance(raised.value, TransientError), "503 with Retry-After, not 400"
    assert not isinstance(raised.value, KeyFailure), f"{name}: an outage is not a refusal"
    message = str(raised.value)
    assert "SELECT" not in message, "no SQL in a reply"
    assert "relation" not in message, "no driver sentence in a reply"
    assert type(error).__name__ in message, "the operator still learns what kind of failure"


async def test_a_counter_that_cannot_be_bumped_does_not_fail_the_request() -> None:
    store = _store(_BrokenPool(psycopg.OperationalError("connection is closed")))

    await store.touch("abc", "asks")  # must not raise: usage is a metric


async def test_a_refusal_is_still_a_refusal() -> None:
    store = _store(_EmptyPool())

    with pytest.raises(KeyNotFound):
        await store.get("abc")
    assert await store.by_digest("0" * 64) is None


def test_waiting_for_a_connection_is_bounded_below_the_pool_default() -> None:
    # psycopg_pool waits 30 s by default; every authenticated request waited that long
    # when the keys database was down.
    assert 0 < POOL_TIMEOUT_S <= 5.0
