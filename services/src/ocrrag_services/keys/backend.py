"""Which keys store this process serves: the JSON file, or Postgres (ADR-0073 §3).

Selection is configuration, not a fork. `OCRAG_KEYS_BACKEND=file` (default) keeps the
battled `keys.json` + `audit.jsonl`; `pg` writes `keys` and the append-only `audit.key_audit`
into their restricted schemas so every replica reads and writes one store — a key revoked
on one node is revoked everywhere at once. `OCRAG_KEYS_DSN` overrides the loopback compose
default. `OCRAG_KEYS_IMPORT` (a
path) does a one-shot, idempotent import of an existing `keys.json` at startup; it is how
a deployment moves without re-minting keys for its clients.

The backend is opened synchronously in `create_app`: a broken database stops the API the
same way a broken keys file always has. In-memory code paths never touch the network.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Protocol, runtime_checkable

from ocrrag_core import ConfigError
from ocrrag_lib_pgstate import sync_probe

from .model import (
    AuditEvent,
    Bucket,
    CreatedKey,
    KeyInvalid,
    KeyRecord,
)
from .store import KeyStore

logger = logging.getLogger(__name__)

KEYS_BACKEND_ENV: Final[str] = "OCRAG_KEYS_BACKEND"
KEYS_DSN_ENV: Final[str] = "OCRAG_KEYS_DSN"
KEYS_IMPORT_ENV: Final[str] = "OCRAG_KEYS_IMPORT"
# The loopback compose Postgres: the same default the sessions backend uses.
DEFAULT_KEYS_DSN: Final[str] = "postgresql://ocrrag_keys:ocrrag@127.0.0.1:55432/ocrrag"


@runtime_checkable
class KeyStoreLike(Protocol):
    """What the routes and the authenticator need from a keys store, either backend."""

    async def list(self) -> tuple[KeyRecord, ...]: ...
    async def by_digest(self, digest: str) -> KeyRecord | None: ...
    async def get(self, key_id: str) -> KeyRecord: ...
    async def stale(self, days: int = 30) -> tuple[KeyRecord, ...]: ...
    async def audit(self, limit: int = 50) -> tuple[AuditEvent, ...]: ...
    async def create(
        self,
        *,
        name: str,
        scopes: Sequence[str],
        expires_at: datetime | None,
        actor: str,
    ) -> CreatedKey: ...
    async def update(
        self,
        key_id: str,
        *,
        actor: str,
        name: str | None = None,
        scopes: Sequence[str] | None = None,
        expires_at: datetime | None = None,
        clear_expiry: bool = False,
    ) -> KeyRecord: ...
    async def rotate(self, key_id: str, *, actor: str) -> CreatedKey: ...
    async def revoke(self, key_id: str, *, actor: str) -> KeyRecord: ...
    async def touch(self, key_id: str, bucket: Bucket | None = None) -> None: ...
    def count_refusal(self, key_id: str) -> None: ...
    async def aclose(self) -> None: ...


def open_keys_store(path: str | Path | None = None) -> KeyStoreLike:
    """Open the configured backend; a broken one is a configuration error, not a default.

    In `pg` mode `path` is ignored: the file is never read, the database is the store.
    """
    backend = os.environ.get(KEYS_BACKEND_ENV, "file").strip().lower() or "file"
    if backend == "file":
        return KeyStore.open(path)
    if backend != "pg":
        raise KeyInvalid(f"OCRAG_KEYS_BACKEND must be 'file' or 'pg', got {backend!r}")

    dsn = os.environ.get(KEYS_DSN_ENV, "").strip() or DEFAULT_KEYS_DSN
    import_path = os.environ.get(KEYS_IMPORT_ENV, "").strip()
    # Sync probe: startup must not depend on an event loop, and a broken database
    # must stop the API, like a broken keys file always has.
    from .pg import PgKeysStore
    from .pg_schema import _DDL, SCHEMA_LOCK_SQL, import_keys_json

    def _assert_audit_schema(conn: Any) -> None:
        if conn.execute("SELECT to_regclass('audit.key_audit')").fetchone()[0] is None:
            raise KeyInvalid(
                "postgres keys audit schema is not initialized; run scripts/db_roles.sql"
            )

    try:
        sync_probe(
            dsn,
            _DDL,
            lock=SCHEMA_LOCK_SQL,
            unavailable="postgres keys backend is unavailable; check OCRAG_KEYS_DSN",
            check=_assert_audit_schema,
        )
    except ConfigError as exc:
        raise KeyInvalid(str(exc)) from exc

    if import_path:
        inserted, skipped = import_keys_json(dsn, Path(import_path))
        logger.info(
            "keys import from %s: %d inserted, %d already present",
            import_path,
            inserted,
            skipped,
        )
    return PgKeysStore(dsn)


__all__ = [
    "DEFAULT_KEYS_DSN",
    "KEYS_BACKEND_ENV",
    "KEYS_DSN_ENV",
    "KEYS_IMPORT_ENV",
    "KeyStoreLike",
    "open_keys_store",
]
