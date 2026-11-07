"""BlobStorePg against a real Postgres: the same contract as the filesystem store's suite.

Skip policy mirrors the session-pg package: an unreachable database is skipped only when
nothing asked for one; `CI=true` or an explicit `OCRAG_BLOBS_PG_DSN` turns the integration
job into a required one and an unreachable database is a failure, never a green skip. The
blob bytes the tests store are tagged with one per-run prefix, so a developer's real rows
are never read or deleted; the session-scoped cleanup removes exactly the digests this
run touched (by content hash, never by scanning the table).
"""

from __future__ import annotations

import hashlib
import os
import uuid
from collections.abc import AsyncIterator, Iterator

import anyio
import psycopg
import pytest
from ocrrag_core import ConfigError, PermanentError
from ocrrag_core.conformance.storage import check_blob_store
from ocrrag_lib_storage import MAX_UPLOAD_BYTES
from ocrrag_services.blobs import (
    DEFAULT_BLOBS_DSN,
    BlobStorePg,
)

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

DSN = os.environ.get("OCRAG_BLOBS_PG_DSN", DEFAULT_BLOBS_DSN)
# One prefix per test run; every payload this run stores carries it.
RUN = uuid.uuid4().hex[:12]
SKIP_REASON = (
    "postgres is not configured: set OCRAG_BLOBS_PG_DSN or run "
    "docker compose up -d db (the compose Postgres on 127.0.0.1:55432)"
)


def _required() -> bool:
    """True when the environment promised a database: CI, or an explicit DSN."""
    return bool(os.environ.get("OCRAG_BLOBS_PG_DSN")) or os.environ.get("CI", "").lower() in {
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


_CONFORMANCE = (b"%PDF-1.7 conformance blob one", b"%PDF-1.7 conformance blob two")
_digests: set[str] = {hashlib.sha256(data).hexdigest() for data in _CONFORMANCE}


def _track(data: bytes) -> str:
    digest = hashlib.sha256(data).hexdigest()
    _digests.add(digest)
    return digest


@pytest.fixture(scope="session")
def pg_available() -> Iterator[bool]:
    _require_postgres()
    yield True
    if not _digests:
        return
    try:
        with psycopg.connect(DSN, connect_timeout=2, autocommit=True) as conn:
            conn.execute("DELETE FROM blobs WHERE digest = ANY(%s)", (sorted(_digests),))
    except psycopg.Error:
        pass  # the probe already reported why there is no database to clean


@pytest.fixture
async def store(pg_available: bool) -> AsyncIterator[BlobStorePg]:
    blob_store = BlobStorePg(DSN)
    try:
        yield blob_store
    finally:
        await blob_store.aclose()


async def test_blob_storage_conformance(store: BlobStorePg) -> None:
    await check_blob_store(store)


async def test_empty_upload_is_refused(store: BlobStorePg) -> None:
    with pytest.raises(ConfigError, match="upload is empty"):
        await store.put(b"")


async def test_oversized_upload_is_refused(store: BlobStorePg) -> None:
    with pytest.raises(ConfigError, match="at most"):
        await store.put(b"x" * (MAX_UPLOAD_BYTES + 1))


async def test_invalid_digest_is_refused(store: BlobStorePg) -> None:
    with pytest.raises(ConfigError, match="not a sha256 digest"):
        await store.read("not-a-digest")
    with pytest.raises(ConfigError, match="not a sha256 digest"):
        await store.delete("AA" + "00" * 30)


async def test_missing_blob_is_a_permanent_error(store: BlobStorePg) -> None:
    digest = hashlib.sha256(f"it-{RUN}-never-stored-{uuid.uuid4().hex}".encode()).hexdigest()
    with pytest.raises(PermanentError, match="gone"):
        await store.read(digest)


async def test_roundtrip_lands_with_the_right_size(store: BlobStorePg) -> None:
    payload = f"it-{RUN}-roundtrip-{uuid.uuid4().hex}".encode()
    digest = _track(payload)
    assert await store.put(payload) == digest
    assert await store.read(digest) == payload
    with psycopg.connect(DSN, connect_timeout=2) as conn:
        row = conn.execute("SELECT size_bytes FROM blobs WHERE digest = %s", (digest,)).fetchone()
    assert row is not None
    assert row[0] == len(payload)


async def test_parallel_puts_of_the_same_bytes_converge(store: BlobStorePg) -> None:
    payload = f"it-{RUN}-parallel-{uuid.uuid4().hex}".encode()
    digest = _track(payload)
    digests: list[str] = []

    async def push() -> None:
        digests.append(await store.put(payload))

    async with anyio.create_task_group() as tasks:
        for _ in range(8):
            tasks.start_soon(push)
    assert set(digests) == {digest}
