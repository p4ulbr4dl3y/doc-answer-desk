"""Fixtures for integration tests: real Postgres + pgvector from docker compose.

Tests are skipped (not failed) when the container is not running, so `pytest` on a
laptop without docker stays green. One probe per session keeps the skip cheap.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from types import MappingProxyType
from typing import Any

import psycopg
import pytest
from ocrrag_core.errors import StoreUnavailable
from ocrrag_plugin_store_pgvector.settings import LOCAL_DSN, PgVectorSettings
from ocrrag_plugin_store_pgvector.store import PgVectorStore

DIM = 8
SKIP_REASON = "postgres+pgvector is not reachable: docker compose -f ... up -d --wait"


@pytest.fixture(scope="session")
def pg_available() -> bool:
    try:
        with psycopg.connect(LOCAL_DSN, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except psycopg.Error:
        return False
    return True


@pytest.fixture
def ns() -> str:
    """Unique namespace per test: no truncation, no order dependence."""
    return f"it_{uuid.uuid4().hex[:12]}"


async def make_store(dim: int = DIM, **overrides: Any) -> PgVectorStore:
    """`overrides` go to the settings model: tests that probe BM25 weights need it."""
    plugin = PgVectorStore()
    settings = PgVectorSettings(dsn=LOCAL_DSN, dim=dim, **overrides)
    try:
        await plugin.setup(settings, MappingProxyType({}))
    except StoreUnavailable as exc:
        await plugin.aclose()
        pytest.skip(f"{SKIP_REASON} ({exc})")
    return plugin


@pytest.fixture
async def store(pg_available: bool) -> AsyncIterator[PgVectorStore]:
    if not pg_available:
        pytest.skip(SKIP_REASON)
    plugin = await make_store()
    try:
        yield plugin
    finally:
        await plugin.aclose()
