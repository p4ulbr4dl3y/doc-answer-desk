"""The one synchronous bootstrap every Postgres-backed store performs at startup.

`CREATE TABLE IF NOT EXISTS` DDL applied the same way in the jobs, keys, sessions and
blobs backends: a sync connect with a short timeout, the DDL in order, an optional check,
and a fail-closed error that names the backend and the variable to fix. Several replicas
may race this at startup; `IF NOT EXISTS` alone is not enough, so callers pass a
`pg_advisory_xact_lock` as `lock` and the race becomes a queue. Async apply paths stay
at their call sites (they run inside pools that own their error semantics); this module is
the shared part.

`psycopg` is imported lazily inside the function: installing this package must not pull
a driver into environments that never open a database.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, Final

from ocrrag_core import PG_CONNECTION_OPTIONS, ConfigError

CONNECT_TIMEOUT: Final[int] = 5


def sync_probe(
    dsn: str,
    ddl: Iterable[str],
    *,
    unavailable: str,
    check: Callable[[Any], None] | None = None,
    lock: str | None = None,
) -> None:
    """Apply `ddl` synchronously or raise `ConfigError` with `unavailable` as the reason.

    `unavailable` is the caller's complete first clause, e.g.
    `"postgres jobs backend is unavailable; check OCRAG_JOBS_DSN"`; only the failing exception
    class is appended in parentheses; driver messages can quote the DSN and are never propagated.
    A broken database must stop the process the same way a broken file always has — this is the
    fail-closed boundary, not a best-effort warmup. `lock` runs before the DDL in the same
    transaction: `CREATE ... IF NOT EXISTS` is not race-free across replicas (see
    `keys/pg_schema.py`).
    """
    try:
        import psycopg
        from psycopg.sql import SQL

        with psycopg.connect(
            dsn, connect_timeout=CONNECT_TIMEOUT, options=PG_CONNECTION_OPTIONS
        ) as conn:
            if lock is not None:
                conn.execute(SQL(lock))  # pyright: ignore[reportArgumentType]
            for statement in ddl:
                conn.execute(SQL(statement))  # pyright: ignore[reportArgumentType]
            if check is not None:
                check(conn)
    except Exception as exc:
        raise ConfigError(f"{unavailable} ({type(exc).__name__})") from exc


__all__ = ["CONNECT_TIMEOUT", "sync_probe"]
