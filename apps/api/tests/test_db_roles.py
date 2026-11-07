"""The application key credential cannot read the corpus (sec3, negative test 12)."""

from __future__ import annotations

import os

import psycopg
import pytest
from psycopg import errors

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

ADMIN_DSN = os.environ.get(
    "OCRAG_DB_ADMIN_DSN", "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag"
)
REQUIRED = bool(os.environ.get("OCRAG_DB_ADMIN_DSN")) or os.environ.get("CI", "").lower() in {
    "1",
    "true",
    "yes",
}


def test_keys_role_cannot_read_store_chunks() -> None:
    """Probe the real role and privileges installed by `scripts/db_roles.sql`.

    The test creates a tiny `store.chunks` relation only inside its transaction when running
    against an empty database; rollback removes it. Production databases already have the
    actual chunks table, which is never modified.
    """
    try:
        with psycopg.connect(ADMIN_DSN, connect_timeout=2) as conn:
            role = conn.execute(
                "SELECT 1 FROM pg_roles WHERE rolname = 'ocrrag_keys'"
            ).fetchone()
            schema = conn.execute(
                "SELECT 1 FROM information_schema.schemata WHERE schema_name = 'store'"
            ).fetchone()
            if role is None or schema is None:
                if REQUIRED:
                    pytest.fail("run scripts/db_roles.sql before the sec3 integration tests")
                pytest.skip("database roles are not bootstrapped; run scripts/db_roles.sql")

            if conn.execute("SELECT to_regclass('store.chunks')").fetchone()[0] is None:
                conn.execute("CREATE TABLE store.chunks (_role_probe boolean)")

            has_select = conn.execute(
                "SELECT has_table_privilege('ocrrag_keys', 'store.chunks', 'SELECT')"
            ).fetchone()[0]
            assert not has_select, "ocrrag_keys must not receive corpus table privileges"

            conn.execute("SET ROLE ocrrag_keys")
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute("SELECT * FROM store.chunks LIMIT 0")
            conn.rollback()
    except psycopg.Error as exc:
        if REQUIRED:
            pytest.fail(f"configured Postgres role check failed: {exc}", pytrace=False)
        pytest.skip(f"Postgres role integration test needs a local database ({exc})")
