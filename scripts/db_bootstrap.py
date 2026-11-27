"""Bootstrap Postgres roles/schemas for integration tests without `psql`.

Reads credentials from the same OCRAG_*_PASSWORD environment variables as
scripts/db_roles.sql. Safe to run repeatedly.
"""

from __future__ import annotations

import os

import psycopg
from psycopg import sql


def _env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"db_bootstrap: missing env var {name}")
    return value


def main() -> int:
    dsn = os.environ.get("OCRAG_DB_ADMIN_DSN", "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag")
    passwords = {
        "ocrrag_admin": _env("OCRAG_ADMIN_PASSWORD"),
        "ocrrag_store": _env("OCRAG_STORE_PASSWORD"),
        "ocrrag_state": _env("OCRAG_STATE_PASSWORD"),
        "ocrrag_keys": _env("OCRAG_KEYS_PASSWORD"),
        "ocrrag_audit": _env("OCRAG_AUDIT_PASSWORD"),
    }

    with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
        # Roles
        for role, password in passwords.items():
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
            if cur.fetchone() is None:
                cur.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(role), sql.Literal(password)
                    )
                )
            cur.execute(
                sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(password)
                )
            )

        cur.execute("ALTER ROLE ocrrag_admin WITH CREATEDB CREATEROLE BYPASSRLS")

        # Membership
        cur.execute("GRANT ocrrag_store, ocrrag_state, ocrrag_keys, ocrrag_audit TO ocrrag_admin")

        # Database-level grants
        cur.execute("SELECT current_database()")
        _row = cur.fetchone()
        assert _row is not None
        db = _row[0]
        cur.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(db)))
        cur.execute(
            sql.SQL(
                "GRANT CONNECT ON DATABASE {} TO "
                "ocrrag_admin, ocrrag_store, ocrrag_state, "
                "ocrrag_keys, ocrrag_audit"
            ).format(sql.Identifier(db))
        )

        # Schema-level grants
        cur.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        cur.execute(
            "GRANT USAGE ON SCHEMA public TO "
            "ocrrag_store, ocrrag_state, ocrrag_keys, "
            "ocrrag_audit, ocrrag_admin"
        )

        # Extension + schemas
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
        for schema in ("store", "state", "keys", "audit"):
            cur.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {} AUTHORIZATION ocrrag_admin").format(
                    sql.Identifier(schema)
                )
            )

        # Each role writes into its own schema, exactly as `scripts/db_roles.sql` sets it up.
        # Without these grants and search paths every table a role created landed in
        # `public`, where CREATE was just revoked, and `make test-integration` failed with
        # «permission denied for schema public» against the very roles it bootstrapped.
        cur.execute("GRANT USAGE, CREATE ON SCHEMA store TO ocrrag_store")
        cur.execute("GRANT USAGE, CREATE ON SCHEMA state TO ocrrag_state")
        cur.execute("GRANT USAGE, CREATE ON SCHEMA keys TO ocrrag_keys")
        cur.execute("GRANT USAGE ON SCHEMA audit TO ocrrag_keys, ocrrag_audit")
        for role, schema in (
            ("ocrrag_store", "store"),
            ("ocrrag_state", "state"),
            ("ocrrag_keys", "keys"),
            ("ocrrag_audit", "audit"),
        ):
            cur.execute(
                sql.SQL("ALTER ROLE {} SET search_path = {}, public").format(
                    sql.Identifier(role), sql.Identifier(schema)
                )
            )

    print("db_bootstrap: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
