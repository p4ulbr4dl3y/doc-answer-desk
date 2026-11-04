"""`PgDocumentCache` against a real Postgres: round-trip, key isolation, self-repair.

An absent database is skipped only when nothing asked for one; `CI=true` or an explicit
`OCR_UNLIMITED_CACHE_DSN` makes an unreachable database a failure. Once the probe passes,
a `StoreUnavailable` from `connect()` is a broken schema, not a missing service. The DSN
comes from `OCR_UNLIMITED_CACHE_DSN`; by default it is the postgres service from
`packages/plugin-store-pgvector/docker-compose.yml` (same instance, different table).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator

import psycopg
import pytest
from ocrrag_core import Document, Page
from ocrrag_core.conformance import check_document_cache
from ocrrag_core.errors import StoreUnavailable
from ocrrag_plugin_ocr_unlimited.cache import PgDocumentCache
from psycopg import sql

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

DSN = os.environ.get(
    "OCR_UNLIMITED_CACHE_DSN",
    "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag",
)
SKIP_REASON = (
    "postgres is not configured: set OCR_UNLIMITED_CACHE_DSN or run "
    "docker compose -f packages/plugin-store-pgvector up -d"
)


def _required() -> bool:
    """True when the environment promised a database: CI, or an explicit DSN."""
    return bool(os.environ.get("OCR_UNLIMITED_CACHE_DSN")) or os.environ.get("CI", "").lower() in {
        "1",
        "true",
        "yes",
    }


def _require_postgres() -> None:
    """Probe before `connect()`: only an absent database is skippable."""
    try:
        with psycopg.connect(DSN, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except psycopg.Error as exc:
        if _required():
            pytest.fail(f"postgres is configured at {DSN} but unreachable: {exc}", pytrace=False)
        pytest.skip(f"{SKIP_REASON} ({exc})")


def _document(hash_suffix: str, text: str = "страница") -> Document:
    sha = f"{hash_suffix:0<64}"
    return Document(
        id=sha[:16],
        source="акт.pdf",
        content_hash=sha,
        pages=(Page(index=0, width=10, height=10, blocks=()),),
        attrs={"ocr": "unlimited", "mode": "base", "dpi": "200"},
    )


@pytest.fixture
async def table() -> AsyncIterator[str]:
    name = f"it_{uuid.uuid4().hex[:12]}"
    yield name
    try:
        async with await psycopg.AsyncConnection.connect(DSN, connect_timeout=2) as conn:
            await conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(name)))
    except psycopg.Error:
        pass  # the probe below already skipped the test; nothing to clean up


@pytest.fixture
async def cache(table: str) -> AsyncIterator[PgDocumentCache]:
    _require_postgres()
    try:
        instance = await PgDocumentCache.connect(DSN, table)
    except StoreUnavailable as exc:
        # The probe passed, so the database is there: this is the schema failing.
        pytest.fail(f"postgres is reachable at {DSN} but the cache schema failed: {exc}")
    try:
        yield instance
    finally:
        await instance.aclose()


async def test_round_trip_and_key_isolation(cache: PgDocumentCache) -> None:
    document = _document("a")
    assert await cache.get(document.content_hash, "fp-1") is None

    await cache.put(document.content_hash, "fp-1", document)
    assert await cache.get(document.content_hash, "fp-1") == document
    assert await cache.get(document.content_hash, "fp-2") is None, "fingerprint separates rows"
    assert await cache.get(_document("b").content_hash, "fp-1") is None, "hash separates rows"


async def test_put_overwrites_the_same_key(cache: PgDocumentCache) -> None:
    document = _document("c")
    await cache.put(document.content_hash, "fp", document)
    replaced = document.model_copy(update={"attrs": {"ocr": "unlimited", "mode": "gundam"}})
    await cache.put(document.content_hash, "fp", replaced)

    stored = await cache.get(document.content_hash, "fp")
    assert stored is not None
    assert stored.attrs["mode"] == "gundam"


async def test_source_uri_is_stored_next_to_the_payload(cache: PgDocumentCache, table: str) -> None:
    document = _document("d")
    await cache.put(document.content_hash, "fp", document)

    async with await psycopg.AsyncConnection.connect(DSN) as conn:
        cursor = await conn.execute(
            sql.SQL("SELECT source_uri, document->>'source' FROM {}").format(sql.Identifier(table))
        )
        row = await cursor.fetchone()
    assert row == ("акт.pdf", "акт.pdf")


async def test_document_cache_conformance(cache: PgDocumentCache) -> None:
    await check_document_cache(cache)


async def test_delete_drops_every_fingerprint_of_one_content_hash(cache: PgDocumentCache) -> None:
    first, second = _document("a"), _document("b")
    await cache.put(first.content_hash, "fp-1", first)
    await cache.put(first.content_hash, "fp-2", first)
    await cache.put(second.content_hash, "fp-1", second)

    await cache.delete(first.content_hash)

    assert await cache.get(first.content_hash, "fp-1") is None
    assert await cache.get(first.content_hash, "fp-2") is None
    assert await cache.get(second.content_hash, "fp-1") == second
    await cache.delete(first.content_hash)  # a missing row is not an error
