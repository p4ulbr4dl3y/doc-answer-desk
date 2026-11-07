"""Backend selection for the blob store: configuration, not a fork (ADR-0073 §3).

These tests never touch a database: the pg branch probes Postgres synchronously at
selection time, so they either fake the connection or use port 1 (reserved, refuses
immediately); the fs branch stays the default. The real database contract lives in
`test_blob_pg.py` under the `postgres` marker.
"""

from __future__ import annotations

import psycopg
import pytest
from ocrrag_core import ConfigError
from ocrrag_lib_storage import BlobStore
from ocrrag_services.blobs import (
    BLOBS_BACKEND_ENV,
    BLOBS_DSN_ENV,
    DEFAULT_BLOBS_DSN,
    BlobStorePg,
    default_blobs,
)


class _FakeSyncConn:
    """Stands in for `psycopg.connect(...)` in the selection probe; records the DDL."""

    def __init__(self, calls: list[str], dsns: list[str]) -> None:
        self._calls = calls
        self._dsns = dsns

    def __enter__(self) -> _FakeSyncConn:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, statement: object) -> None:
        self._calls.append(str(statement))


def _fake_connect(monkeypatch: pytest.MonkeyPatch) -> tuple[list[str], list[str]]:
    calls: list[str] = []
    dsns: list[str] = []

    def fake_connect(dsn: str, **_kwargs: object) -> _FakeSyncConn:
        dsns.append(dsn)
        return _FakeSyncConn(calls, dsns)

    monkeypatch.setattr(psycopg, "connect", fake_connect)
    return calls, dsns


def test_fs_is_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(BLOBS_BACKEND_ENV, raising=False)
    monkeypatch.delenv(BLOBS_DSN_ENV, raising=False)
    store = default_blobs("some-root")
    assert isinstance(store, BlobStore)
    assert str(store.root) == "some-root"


def test_blank_backend_env_keeps_fs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(BLOBS_BACKEND_ENV, "   ")
    monkeypatch.delenv(BLOBS_DSN_ENV, raising=False)
    assert isinstance(default_blobs("some-root"), BlobStore)


def test_pg_backend_uses_the_loopback_dsn_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls, dsns = _fake_connect(monkeypatch)
    monkeypatch.setenv(BLOBS_BACKEND_ENV, "pg")
    monkeypatch.delenv(BLOBS_DSN_ENV, raising=False)
    store = default_blobs("some-root")
    assert isinstance(store, BlobStorePg)
    assert dsns == [DEFAULT_BLOBS_DSN]
    assert any("CREATE TABLE IF NOT EXISTS blobs" in call for call in calls)


def test_pg_backend_honours_an_explicit_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    _calls, dsns = _fake_connect(monkeypatch)
    monkeypatch.setenv(BLOBS_BACKEND_ENV, "pg")
    monkeypatch.setenv(BLOBS_DSN_ENV, "postgresql://example:secret@db.internal:5432/ocrrag")
    store = default_blobs("some-root")
    assert isinstance(store, BlobStorePg)
    assert dsns == ["postgresql://example:secret@db.internal:5432/ocrrag"]
    assert store.dsn == "postgresql://example:secret@db.internal:5432/ocrrag"


def test_backend_selection_is_case_insensitive(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_connect(monkeypatch)
    monkeypatch.setenv(BLOBS_BACKEND_ENV, " PG ")
    assert isinstance(default_blobs("some-root"), BlobStorePg)


def test_unknown_backend_is_a_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(BLOBS_BACKEND_ENV, "mysql")
    with pytest.raises(ConfigError, match="OCRAG_BLOBS"):
        default_blobs("some-root")


def test_pg_backend_unreachable_stops_the_service(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(BLOBS_BACKEND_ENV, "pg")
    # Port 1 is reserved and refuses connections immediately.
    monkeypatch.setenv(BLOBS_DSN_ENV, "postgresql://127.0.0.1:1/nope")
    with pytest.raises(ConfigError, match="OCRAG_BLOBS_DSN"):
        default_blobs("some-root")
