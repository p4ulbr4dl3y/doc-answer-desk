"""Fixtures for integration tests: real Postgres + pgvector from docker compose.

An unreachable database is skipped only when nothing asked for one: `CI=true` or an
explicit `OCRAG_PGVECTOR_DSN` means the job promised Postgres, so a connection failure is a
test failure, not a green skip. Once the probe succeeds, a `StoreUnavailable` from
`setup()` is never turned into a skip: a reachable database that rejects the DDL is a
broken schema or SQL, which is exactly what these tests exist to catch.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Iterator
from types import MappingProxyType
from typing import Any

import psycopg
import pytest
from ocrrag_core.errors import StoreUnavailable
from ocrrag_plugin_store_pgvector.settings import LOCAL_DSN, PgVectorSettings
from ocrrag_plugin_store_pgvector.store import PgVectorStore
from psycopg import sql

DIM = 8
DSN = os.environ.get("OCRAG_PGVECTOR_DSN", LOCAL_DSN)
# The retrieval knobs a production spec states; a test store runs on the measured ones.
KNOBS: dict[str, float] = {"hnsw_ef_search": 40, "bm25_k1": 1.2, "bm25_b": 0.75}
# Tests own a table per session: a developer database may already hold `chunks` at another
# `dim`, and tests must not read, write or depend on that data.
TABLE = f"it_{uuid.uuid4().hex[:12]}"
SKIP_REASON = (
    "postgres+pgvector is not configured: set OCRAG_PGVECTOR_DSN or run "
    "docker compose -f packages/plugin-store-pgvector/docker-compose.yml up -d --wait"
)


def _required() -> bool:
    """True when the environment promised a database: CI, or an explicit DSN."""
    return bool(os.environ.get("OCRAG_PGVECTOR_DSN")) or os.environ.get("CI", "").lower() in {
        "1",
        "true",
        "yes",
    }


def _require_postgres() -> None:
    """Probe the socket and auth before `setup()`: only absence is skippable."""
    try:
        with psycopg.connect(DSN, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except psycopg.Error as exc:
        if _required():
            pytest.fail(
                f"postgres+pgvector is configured at {DSN} but unreachable: {exc}",
                pytrace=False,
            )
        pytest.skip(f"{SKIP_REASON} ({exc})")


def drop_tables(table: str) -> None:
    """Drop every table the store creates for `table`, ignoring an already-gone database."""
    suffixes = ("_cells", "_tables", "_blocks", "_pages", "_documents", "")
    try:
        with psycopg.connect(DSN, connect_timeout=2, autocommit=True) as conn:
            for suffix in suffixes:
                conn.execute(
                    sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(
                        sql.Identifier(f"{table}{suffix}")
                    )
                )
    except psycopg.Error:
        pass  # the probe already reported why there is no database to clean


@pytest.fixture(scope="session")
def pg_available() -> Iterator[bool]:
    _require_postgres()
    yield True
    drop_tables(TABLE)


@pytest.fixture
def ns() -> str:
    """Unique namespace per test: no truncation, no order dependence."""
    return f"it_{uuid.uuid4().hex[:12]}"


async def make_store(dim: int = DIM, **overrides: Any) -> PgVectorStore:
    """`overrides` go to the settings model: tests that probe BM25 weights need it."""
    _require_postgres()
    overrides.setdefault("table", TABLE)
    plugin = PgVectorStore()
    settings = PgVectorSettings(dsn=DSN, dim=dim, **{**KNOBS, **overrides})
    try:
        await plugin.setup(settings, MappingProxyType({}))
    except StoreUnavailable:
        await plugin.aclose()
        # The probe passed: the database is there, so a failed setup is a schema/SQL bug.
        raise
    return plugin


@pytest.fixture
async def store(pg_available: bool) -> AsyncIterator[PgVectorStore]:
    plugin = await make_store()
    try:
        yield plugin
    finally:
        await plugin.aclose()
