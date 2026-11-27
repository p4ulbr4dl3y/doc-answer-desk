"""Fixtures for integration tests: the compose Postgres, probed once per session.

The skip policy mirrors `plugin-store-pgvector`: an unreachable database is skipped only
when nothing asked for one. `CI=true` or an explicit `OCRAG_SESSION_PG_DSN` means the job
promised Postgres, so a connection failure is a test failure, not a green skip. Once the
probe succeeds, the journal applies its DDL itself; a reachable database that rejects the
DDL is a bug in `PgSessionLog`, never a skip.

Tests mint session ids under one per-run prefix, so a developer's real rows are never
read, renamed or deleted; the session-scoped cleanup drops only the prefix's rows.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Iterator

import psycopg
import pytest
from ocrrag_session_pg import PgSessionLog

DSN = os.environ.get("OCRAG_SESSION_PG_DSN", "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag")
# One prefix per test run: every session id starts with it, so cleanup is a single delete.
PREFIX = f"it{uuid.uuid4().hex[:12]}"
SKIP_REASON = (
    "postgres is not configured: set OCRAG_SESSION_PG_DSN or run "
    "docker compose up -d db (the compose Postgres on 127.0.0.1:55432)"
)


def _required() -> bool:
    """True when the environment promised a database: CI, or an explicit DSN."""
    return bool(os.environ.get("OCRAG_SESSION_PG_DSN")) or os.environ.get("CI", "").lower() in {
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


def session_id() -> str:
    """A unique id for one test, under the run's prefix."""
    return f"{PREFIX}-{uuid.uuid4().hex[:8]}"


@pytest.fixture(scope="session")
def pg_available() -> Iterator[bool]:
    _require_postgres()
    yield True
    try:
        with psycopg.connect(DSN, connect_timeout=2, autocommit=True) as conn:
            # ON DELETE CASCADE takes the events with the headers.
            conn.execute("DELETE FROM sessions WHERE session_id LIKE %s", (PREFIX + "-%",))
    except psycopg.Error:
        pass  # the probe already reported why there is no database to clean


@pytest.fixture
async def log(pg_available: bool) -> AsyncIterator[PgSessionLog]:
    journal = PgSessionLog(DSN)
    try:
        yield journal
    finally:
        await journal.aclose()
