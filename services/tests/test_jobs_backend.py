"""Selection of the jobs backend: file by default, Postgres on demand, never silent."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
from ocrrag_core import ConfigError
from ocrrag_services.jobs import backend as jobs_backend
from ocrrag_services.jobs import open_jobs_ledger
from ocrrag_services.jobs.pg import PgJobsLedger
from ocrrag_services.jobs.registry import MAX_ATTEMPTS
from ocrrag_services.jobs.store import FileLedger


def test_file_is_the_default_and_needs_no_database(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("OCRAG_JOBS_BACKEND", raising=False)
    ledger = open_jobs_ledger(tmp_path / "jobs")
    assert isinstance(ledger, FileLedger)
    assert not ledger.supports_leases


def test_an_unknown_backend_is_a_configuration_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("OCRAG_JOBS_BACKEND", "sqlite")
    with pytest.raises(ConfigError, match="OCRAG_JOBS_BACKEND"):
        open_jobs_ledger(tmp_path / "jobs")


def test_an_unreachable_postgres_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OCRAG_JOBS_BACKEND", "pg")
    # Port 1 refuses instantly; the point is the refusal, not the timeout.
    monkeypatch.setenv("OCRAG_JOBS_DSN", "postgresql://ocrrag:ocrrag@127.0.0.1:1/ocrrag")
    monkeypatch.delenv("OCRAG_JOBS_IMPORT", raising=False)
    with pytest.raises(ConfigError, match="postgres jobs backend"):
        open_jobs_ledger(None)


class _FakeConn:
    def __init__(self) -> None:
        self.executed: list[str] = []

    def __enter__(self) -> _FakeConn:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def execute(self, statement: object) -> None:
        self.executed.append(str(statement))


def test_pg_selection_runs_the_ddl_and_ignores_the_journal_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _FakeConn()
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: fake)
    monkeypatch.setenv("OCRAG_JOBS_BACKEND", "pg")
    monkeypatch.setenv("OCRAG_JOBS_DSN", "postgresql://example.invalid/ocrrag")
    monkeypatch.delenv("OCRAG_JOBS_IMPORT", raising=False)
    ignored = tmp_path / "journal-dir-that-must-not-be-created"
    ledger = open_jobs_ledger(ignored)
    assert isinstance(ledger, PgJobsLedger)
    assert fake.executed, "the DDL must run at startup"
    assert not ignored.exists(), "in pg mode the database is the journal"


def test_a_configured_import_runs_once_with_the_attempt_cap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _FakeConn()
    calls: list[tuple[str, str, int]] = []
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: fake)
    monkeypatch.setenv("OCRAG_JOBS_BACKEND", "pg")
    monkeypatch.setenv("OCRAG_JOBS_DSN", "postgresql://example.invalid/ocrrag")
    monkeypatch.setenv("OCRAG_JOBS_IMPORT", str(tmp_path))
    monkeypatch.setattr(
        jobs_backend,
        "import_jobs_jsonl",
        lambda dsn, path, *, max_attempts: calls.append((dsn, str(path), max_attempts)) or (2, 0),
    )
    open_jobs_ledger(None)
    assert calls == [("postgresql://example.invalid/ocrrag", str(tmp_path), MAX_ATTEMPTS)]
