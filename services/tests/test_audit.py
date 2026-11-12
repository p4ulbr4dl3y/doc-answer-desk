"""The operations journal: identifiers and volumes per request, never content.

The rules under test are the ones F-13 exists for: every operation lands one row with
its `request_id`; the JSONL backend never refuses the operation it traces; the Postgres
backend fails loudly instead of losing the trace; and the backend choice is
configuration, not a fork.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from ocrrag_core import ConfigError
from ocrrag_services.audit import (
    ASK,
    INGEST,
    AuditEntry,
    AuditFailure,
    JsonlAuditStore,
    PgAuditStore,
    open_audit_store,
    utcnow,
)


def _entry(action: str = INGEST, request_id: str = "req-1") -> AuditEntry:
    return AuditEntry(
        request_id=request_id,
        at=utcnow(),
        subject="key:abc12345",
        key_id="abc12345",
        scope="ingest",
        action=action,
        resource="doc-1",
        result="ok",
        bytes=12,
        status=200,
    )


async def test_jsonl_round_trip_is_newest_first(tmp_path: Path) -> None:
    store = JsonlAuditStore(tmp_path / "operations.jsonl")
    await store.append(_entry(INGEST, "req-1"))
    await store.append(_entry(ASK, "req-2"))
    events = await store.list()
    assert [event.request_id for event in events] == ["req-2", "req-1"]
    assert events[0].action == ASK
    assert events[0].bytes == 12
    assert events[0].status == 200


async def test_jsonl_filters_by_action_and_request_id(tmp_path: Path) -> None:
    store = JsonlAuditStore(tmp_path / "operations.jsonl")
    await store.append(_entry(INGEST, "req-1"))
    await store.append(_entry(ASK, "req-2"))
    assert [event.action for event in await store.list(action=ASK)] == [ASK]
    assert [event.request_id for event in await store.list(request_id="req-1")] == ["req-1"]


async def test_jsonl_append_never_refuses_the_operation(tmp_path: Path) -> None:
    """Profile A best-effort: an unwritable journal warns, it does not raise (ADR-0074 §8)."""
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    store = JsonlAuditStore(blocker / "operations.jsonl")
    await store.append(_entry())
    assert await store.list() == ()


async def test_jsonl_entry_carries_no_content(tmp_path: Path) -> None:
    store = JsonlAuditStore(tmp_path / "operations.jsonl")
    await store.append(_entry())
    (event,) = await store.list()
    assert "Акт подписан" not in event.model_dump_json()
    assert event.resource == "doc-1"


def test_open_audit_store_rejects_unknown_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OCRAG_AUDIT_BACKEND", "redis")
    with pytest.raises(ConfigError):
        open_audit_store(tmp_path / "operations.jsonl")


def test_open_audit_store_defaults_to_jsonl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OCRAG_AUDIT_BACKEND", raising=False)
    assert isinstance(open_audit_store(tmp_path / "operations.jsonl"), JsonlAuditStore)


async def test_pg_backend_reports_write_failure_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """Profile B: the row lands in a transaction, a failure raises instead of warning."""

    class _FailingPool:
        def connection(self):  # type: ignore[no-untyped-def]
            raise ConnectionError("db is gone")

        async def close(self) -> None:
            return None

    import psycopg_pool

    monkeypatch.setattr(psycopg_pool, "AsyncConnectionPool", lambda *a, **k: _FailingPool())
    store = PgAuditStore("postgresql://ocrrag_audit:x@127.0.0.1:1/ocrrag")
    with pytest.raises(AuditFailure):
        await store.append(_entry())
