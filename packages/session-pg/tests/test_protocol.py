"""Protocol surface — runs without a database."""

from __future__ import annotations

import pytest
from ocrrag_session_jsonl import SessionError, SessionStore
from ocrrag_session_pg import PgSessionLog


def test_pg_log_satisfies_the_session_store_protocol() -> None:
    journal = PgSessionLog("postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag")
    assert isinstance(journal, SessionStore)


def test_blank_dsn_is_rejected_at_construction() -> None:
    with pytest.raises(SessionError):
        PgSessionLog("   ")


async def test_unreachable_dsn_fails_on_first_use_not_at_construction() -> None:
    # Port 9 is the discard port: connection refused, fast. The log must stay
    # constructible so app wiring does not dial the database at import time.
    journal = PgSessionLog("postgresql://127.0.0.1:9/none?connect_timeout=1")
    with pytest.raises(SessionError) as excinfo:
        await journal.list_sessions()
    assert "postgres journal is unavailable" in str(excinfo.value)
