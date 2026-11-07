"""Backend selection for the session journal: configuration, not a fork (ADR-0073 §3).

These tests never touch a database: the pg branch constructs `PgSessionLog`, which does
not dial Postgres until first use, and the jsonl branch stays the default.
"""

from __future__ import annotations

import pytest
from ocrrag_core import ConfigError
from ocrrag_services.journal import (
    DEFAULT_SESSIONS_DSN,
    SESSIONS_BACKEND_ENV,
    SESSIONS_DSN_ENV,
    default_journal,
)
from ocrrag_session_jsonl import SessionLog, SessionStore
from ocrrag_session_pg import PgSessionLog


def test_jsonl_is_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(SESSIONS_BACKEND_ENV, raising=False)
    journal = default_journal("somewhere")
    assert isinstance(journal, SessionLog)
    assert str(journal.root) == "somewhere"


def test_blank_backend_env_keeps_jsonl(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SESSIONS_BACKEND_ENV, "   ")
    assert isinstance(default_journal("somewhere"), SessionLog)


def test_pg_backend_uses_the_loopback_dsn_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SESSIONS_BACKEND_ENV, "pg")
    monkeypatch.delenv(SESSIONS_DSN_ENV, raising=False)
    journal = default_journal("somewhere")
    assert isinstance(journal, PgSessionLog)
    assert isinstance(journal, SessionStore)
    assert journal.dsn == DEFAULT_SESSIONS_DSN


def test_pg_backend_honours_an_explicit_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SESSIONS_BACKEND_ENV, "pg")
    monkeypatch.setenv(SESSIONS_DSN_ENV, "postgresql://example:secret@db.internal:5432/ocrrag")
    journal = default_journal("somewhere")
    assert isinstance(journal, PgSessionLog)
    assert journal.dsn == "postgresql://example:secret@db.internal:5432/ocrrag"


def test_backend_selection_is_case_insensitive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SESSIONS_BACKEND_ENV, " PG ")
    assert isinstance(default_journal("somewhere"), PgSessionLog)


def test_unknown_backend_is_a_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SESSIONS_BACKEND_ENV, "mysql")
    with pytest.raises(ConfigError, match="OCRAG_SESSIONS_BACKEND"):
        default_journal("somewhere")
