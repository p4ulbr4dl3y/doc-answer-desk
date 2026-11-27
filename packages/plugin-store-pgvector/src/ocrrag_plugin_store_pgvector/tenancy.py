"""Tenancy DDL for the pgvector store: owner indexes, RLS and the backfill (ADR-0075).

`schema` owns what the database *is*; this module owns the one reason tenancy changes
it. The owner lives in `attrs`, so the fence is an expression index plus a row policy,
not a column: old rows without an owner stay invisible until the backfill names them."""

from __future__ import annotations

import os

from psycopg import sql

from .settings import PgVectorSettings


def owner_idx(name: str, table: sql.Identifier) -> sql.Composed:
    return sql.SQL("CREATE INDEX IF NOT EXISTS {i} ON {t} (ns, ((attrs ->> 'owner')))").format(
        i=sql.Identifier(name), t=table
    )


def gin_idx(name: str, table: sql.Identifier) -> sql.Composed:
    return sql.SQL("CREATE INDEX IF NOT EXISTS {i} ON {t} USING gin (attrs)").format(
        i=sql.Identifier(name), t=table
    )


def _rls_predicate(attrs: sql.Composable) -> sql.Composable:
    """Which rows the current seat may observe (ADR-0075, second layer)."""
    claim = sql.SQL("current_setting('ocrrag.owner', true)")
    owner = sql.SQL("({a} ->> 'owner')").format(a=attrs)
    return sql.SQL(
        "(({c} IS NULL AND {o} IS NULL) OR {o} = {c}"
        " OR {o} = '*' OR ({c} = '*' AND {o} IS NOT NULL))"
    ).format(c=claim, o=owner)


def tenancy_rls() -> bool:
    """The second layer only exists where the fence does (ADR-0075)."""
    if os.environ.get("OCRAG_TENANCY", "single").strip().lower() != "multi":
        return False
    return os.environ.get("OCRAG_TENANCY_RLS", "on").strip().lower() != "off"


def rls_ddl(settings: PgVectorSettings) -> tuple[sql.SQL | sql.Composed, ...]:
    """Reconcile the tenancy second layer with the operator's env (ADR-0075).

    `install_schema` runs on every setup, so a mode switch applies on restart: `multi`
    (re)installs the policies, anything else drops them. Order matters: the drop and
    the backfill run before the policies exist, because a live policy would hide the
    ownerless rows the backfill must stamp. The claim arrives per request via
    `SET LOCAL ocrrag.owner`; without it only ownerless (single-mode) or public rows
    are visible, never another owner's (fail-closed). Child tables join the fence
    through their document row, so a direct read of a page still answers the owner."""
    base = settings.table
    docs_name = f"{base}_documents"
    tables = (base, *(f"{base}_{s}" for s in ("documents", "pages", "blocks", "tables", "cells")))
    ddl: list[sql.SQL | sql.Composed] = []
    for name in tables:
        ddl.append(
            sql.SQL("DROP POLICY IF EXISTS ocrrag_tenancy ON {t}").format(t=sql.Identifier(name))
        )
    if not tenancy_rls():
        ddl.extend(
            sql.SQL("ALTER TABLE {t} DISABLE ROW LEVEL SECURITY").format(t=sql.Identifier(n))
            for n in tables
        )
        return tuple(ddl)
    owner = os.environ.get("OCRAG_TENANCY_BACKFILL_OWNER", "").strip()
    if owner:
        stamp = sql.SQL(
            "UPDATE {t} SET attrs = attrs || jsonb_build_object('owner', {o})"
            " WHERE attrs ->> 'owner' IS NULL"
        )
        for name in (base, docs_name):
            ddl.append(stamp.format(t=sql.Identifier(name), o=sql.Literal(owner)))
    documents = sql.Identifier(docs_name)
    for name in tables:
        table = sql.Identifier(name)
        if name in (base, docs_name):
            using = _rls_predicate(sql.SQL("attrs"))
            check: sql.Composable = sql.SQL(" WITH CHECK ({u})").format(u=using)
        else:
            using = sql.SQL(
                "EXISTS (SELECT 1 FROM {d} AS d WHERE d.ns = {t}.ns"
                " AND d.document_id = {t}.document_id AND {p})"
            ).format(d=documents, t=table, p=_rls_predicate(sql.SQL("d.attrs")))
            check = sql.SQL("")
        ddl.append(sql.SQL("ALTER TABLE {t} ENABLE ROW LEVEL SECURITY").format(t=table))
        ddl.append(sql.SQL("ALTER TABLE {t} FORCE ROW LEVEL SECURITY").format(t=table))
        ddl.append(
            sql.SQL("CREATE POLICY ocrrag_tenancy ON {t} USING ({u}){c}").format(
                t=table, u=using, c=check
            )
        )
    return tuple(ddl)
