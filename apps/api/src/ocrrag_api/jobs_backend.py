"""Which jobs ledger this process serves: the journal on disk, or Postgres (ADR-0073 §4).

Selection is configuration, not a fork. `OCRAG_JOBS_BACKEND=file` (default) keeps the
battled one-JSON-document-per-job journal; `pg` writes the `jobs` table so every replica
claims from one queue, a job holds a 30 s lease with a heartbeat, and admission is
serialized across the cluster (`admit` takes `pg_advisory_xact_lock`). `OCRAG_JOBS_DSN`
overrides the loopback compose default. `OCRAG_JOBS_IMPORT` (a path to a file journal
directory) imports it once, idempotently, at startup — how a deployment moves without
losing queued ingest.

The backend is opened synchronously in `create_app`: a broken database stops the API,
like a broken journal does. In `pg` mode `root` is ignored: the database is the journal.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Final

from ocrrag_core import ConfigError
from ocrrag_core.postgres import PG_CONNECTION_OPTIONS

from .data_paths import DEFAULT_JOBS_ROOT
from .job_registry import MAX_ATTEMPTS
from .jobs_pg import PgJobsLedger
from .jobs_pg_schema import _CONNECT_TIMEOUT, _DDL, import_jobs_jsonl
from .jobs_store import FileLedger, JobLedger

logger = logging.getLogger(__name__)

JOBS_BACKEND_ENV: Final[str] = "OCRAG_JOBS_BACKEND"
JOBS_DSN_ENV: Final[str] = "OCRAG_JOBS_DSN"
JOBS_IMPORT_ENV: Final[str] = "OCRAG_JOBS_IMPORT"
# The loopback compose Postgres: the same default the other backends use.
DEFAULT_JOBS_DSN: Final[str] = "postgresql://ocrrag_state:ocrrag@127.0.0.1:55432/ocrrag"


def open_jobs_ledger(root: str | Path | None = DEFAULT_JOBS_ROOT) -> JobLedger:
    """Open the configured backend; a broken one is a configuration error, not a default.

    In `pg` mode `root` is ignored: the database is the journal.
    """
    backend = os.environ.get(JOBS_BACKEND_ENV, "file").strip().lower() or "file"
    if backend == "file":
        return FileLedger(root)
    if backend != "pg":
        raise ConfigError(f"OCRAG_JOBS_BACKEND must be 'file' or 'pg', got {backend!r}")

    dsn = os.environ.get(JOBS_DSN_ENV, "").strip() or DEFAULT_JOBS_DSN
    import_path = os.environ.get(JOBS_IMPORT_ENV, "").strip()
    # Sync probe: startup must not depend on an event loop, and a broken database
    # must stop the API, like a broken journal directory always has.
    import psycopg
    from psycopg.sql import SQL

    try:
        with psycopg.connect(dsn, connect_timeout=_CONNECT_TIMEOUT, options=PG_CONNECTION_OPTIONS) as conn:
            for statement in _DDL:
                conn.execute(SQL(statement))
    except Exception as exc:
        raise ConfigError(
            f"postgres jobs backend is unavailable ({exc}); check OCRAG_JOBS_DSN"
        ) from exc

    if import_path:
        inserted, skipped = import_jobs_jsonl(dsn, Path(import_path), max_attempts=MAX_ATTEMPTS)
        logger.info(
            "jobs import from %s: %d inserted, %d already present",
            import_path,
            inserted,
            skipped,
        )
    return PgJobsLedger(dsn)


__all__ = [
    "DEFAULT_JOBS_DSN",
    "JOBS_BACKEND_ENV",
    "JOBS_DSN_ENV",
    "JOBS_IMPORT_ENV",
    "open_jobs_ledger",
]
