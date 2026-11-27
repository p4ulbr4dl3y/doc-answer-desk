"""DDL, schema versioning and table-name helpers for the pgvector store.

Everything that decides what the database *is* lives here: the `chunks` table, the canonical
document graph beside it, the indexes over both, and the one-time migrations that upgrade a
table written by an older store version. Queries never build DDL; only `install_schema` does.
Installation holds the shared `ocrrag:schema` advisory lock: `CREATE ... IF NOT EXISTS` is
not safe when replicas cold-start together (see `keys_pg_schema`).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from ocrrag_core.errors import StoreUnavailable
from psycopg import sql

from . import tenancy
from .settings import PgVectorSettings

if TYPE_CHECKING:
    from .store import PgVectorStore

_DIM_RE = re.compile(r"^vector\((?P<dim>\d+)\)$")

_SCHEMA_LOCK_SQL = sql.SQL("SELECT pg_advisory_xact_lock(hashtext('ocrrag:schema'))")


def need_settings(store: PgVectorStore) -> PgVectorSettings:
    settings = store._settings
    if settings is None:
        raise StoreUnavailable("pgvector: store is not set up (call setup() first)")
    return settings


def table(store: PgVectorStore) -> str:
    return need_settings(store).table


def documents_table(store: PgVectorStore) -> str:
    """Document metadata lives beside the chunks: one namespace, one pair of tables."""
    return f"{table(store)}_documents"


def pages_table(store: PgVectorStore) -> str:
    return f"{table(store)}_pages"


def blocks_table(store: PgVectorStore) -> str:
    return f"{table(store)}_blocks"


def tables_table(store: PgVectorStore) -> str:
    return f"{table(store)}_tables"


def cells_table(store: PgVectorStore) -> str:
    return f"{table(store)}_cells"


def canonical_tables(store: PgVectorStore) -> tuple[str, ...]:
    """Every table that stores a canonical document, in dependency order."""
    return (
        documents_table(store),
        pages_table(store),
        blocks_table(store),
        tables_table(store),
        cells_table(store),
    )


def _base_ddl(settings: PgVectorSettings) -> tuple[sql.SQL | sql.Composed, ...]:
    """Tables and indexes a fresh database needs; `IF NOT EXISTS` makes it idempotent."""
    table_id = sql.Identifier(settings.table)
    docs_id = sql.Identifier(f"{settings.table}_documents")
    dim = sql.Literal(settings.dim)
    return (
        sql.SQL(
            """
            CREATE TABLE IF NOT EXISTS {table} (
                ns text NOT NULL,
                chunk_id text NOT NULL,
                document_id text NOT NULL,
                text text NOT NULL,
                page_from integer NOT NULL,
                page_to integer NOT NULL,
                order_idx integer NOT NULL,
                block_ids text[] NOT NULL DEFAULT '{{}}',
                attrs jsonb NOT NULL DEFAULT '{{}}'::jsonb,
                embedding vector({dim}) NOT NULL,
                tsv tsvector NOT NULL,
                -- -1 marks rows written before BM25: search_lexical backfills them.
                doc_len integer NOT NULL DEFAULT -1,
                PRIMARY KEY (ns, chunk_id)
            )
            """
        ).format(table=table_id, dim=dim),
        sql.SQL("CREATE INDEX IF NOT EXISTS {idx} ON {table} (ns, document_id)").format(
            idx=sql.Identifier(f"{settings.table}_ns_document_idx"), table=table_id
        ),
        sql.SQL(
            """
            CREATE TABLE IF NOT EXISTS {documents} (
                ns text NOT NULL,
                document_id text NOT NULL,
                source text NOT NULL DEFAULT '',
                source_name text NOT NULL DEFAULT '',
                content_hash text NOT NULL DEFAULT '',
                media_type text NOT NULL DEFAULT '',
                page_count integer NOT NULL DEFAULT 0,
                -- Denormalised from the chunk rows in the same transaction (ADR-0068):
                -- the corpus listing must not aggregate every chunk to name one document.
                chunk_count integer NOT NULL DEFAULT 0,
                chunk_page_from integer NOT NULL DEFAULT 0,
                chunk_page_to integer NOT NULL DEFAULT 0,
                -- Sum of the chunks' BM25 lengths, so corpus avgdl is one scan over
                -- documents instead of every chunk (PERF-05).
                chunk_len_sum bigint NOT NULL DEFAULT 0,
                title text NOT NULL DEFAULT '',
                title_source text NOT NULL DEFAULT '',
                heading text NOT NULL DEFAULT '',
                origin text NOT NULL DEFAULT '',
                attrs jsonb NOT NULL DEFAULT '{{}}'::jsonb,
                created_at timestamptz NOT NULL DEFAULT now(),
                PRIMARY KEY (ns, document_id)
            )
            """
        ).format(documents=sql.Identifier(f"{settings.table}_documents")),
        sql.SQL(
            """
            CREATE TABLE IF NOT EXISTS {pages} (
                ns text NOT NULL,
                document_id text NOT NULL,
                page_no integer NOT NULL,
                width integer NOT NULL DEFAULT 0,
                height integer NOT NULL DEFAULT 0,
                text text NOT NULL DEFAULT '',
                -- Whether the engine already emitted the reading order (ADR-0044).
                ordered boolean NOT NULL DEFAULT false,
                PRIMARY KEY (ns, document_id, page_no)
            )
            """
        ).format(pages=sql.Identifier(f"{settings.table}_pages")),
        sql.SQL(
            """
            CREATE TABLE IF NOT EXISTS {blocks} (
                ns text NOT NULL,
                document_id text NOT NULL,
                block_id text NOT NULL,
                page_no integer NOT NULL,
                order_idx integer NOT NULL,
                kind text NOT NULL,
                text text NOT NULL,
                bbox jsonb,
                confidence real NOT NULL DEFAULT 1.0,
                PRIMARY KEY (ns, document_id, page_no, block_id)
            )
            """
        ).format(blocks=sql.Identifier(f"{settings.table}_blocks")),
        sql.SQL(
            """
            CREATE TABLE IF NOT EXISTS {tables} (
                ns text NOT NULL,
                document_id text NOT NULL,
                table_id text NOT NULL,
                table_no integer NOT NULL DEFAULT 0,
                page_no integer NOT NULL,
                block_id text NOT NULL,
                n_rows integer NOT NULL DEFAULT 0,
                n_cols integer NOT NULL DEFAULT 0,
                PRIMARY KEY (ns, document_id, table_id)
            )
            """
        ).format(tables=sql.Identifier(f"{settings.table}_tables")),
        sql.SQL(
            """
            CREATE TABLE IF NOT EXISTS {cells} (
                ns text NOT NULL,
                document_id text NOT NULL,
                table_id text NOT NULL,
                row_no integer NOT NULL,
                col_no integer NOT NULL,
                rowspan integer NOT NULL DEFAULT 1,
                colspan integer NOT NULL DEFAULT 1,
                header boolean NOT NULL DEFAULT false,
                text text NOT NULL DEFAULT '',
                PRIMARY KEY (ns, document_id, table_id, row_no, col_no)
            )
            """
        ).format(cells=sql.Identifier(f"{settings.table}_cells")),
        sql.SQL(
            "CREATE INDEX IF NOT EXISTS {idx} ON {blocks} (ns, document_id, page_no, order_idx)"
        ).format(
            idx=sql.Identifier(f"{settings.table}_blocks_doc_idx"),
            blocks=sql.Identifier(f"{settings.table}_blocks"),
        ),
        sql.SQL("CREATE INDEX IF NOT EXISTS {idx} ON {documents} (ns, content_hash)").format(
            idx=sql.Identifier(f"{settings.table}_documents_hash_idx"),
            documents=sql.Identifier(f"{settings.table}_documents"),
        ),
        # ADR-0075: the owner lives in `attrs`, so the fence needs an expression
        # index; the GIN keeps tag filters (including a caller-supplied owner) indexed.
        tenancy.owner_idx(f"{settings.table}_ns_owner_idx", table_id),
        tenancy.gin_idx(f"{settings.table}_attrs_gin_idx", table_id),
        tenancy.owner_idx(f"{settings.table}_documents_ns_owner_idx", docs_id),
        tenancy.gin_idx(f"{settings.table}_documents_attrs_gin_idx", docs_id),
        sql.SQL("CREATE INDEX IF NOT EXISTS {idx} ON {table} USING gin (tsv)").format(
            idx=sql.Identifier(f"{settings.table}_tsv_gin_idx"), table=table_id
        ),
        sql.SQL(
            "CREATE INDEX IF NOT EXISTS {idx} ON {table} USING hnsw (embedding vector_cosine_ops)"
        ).format(idx=sql.Identifier(f"{settings.table}_embedding_hnsw_idx"), table=table_id),
    )


async def _migration_ddl(
    store: PgVectorStore, settings: PgVectorSettings
) -> tuple[sql.SQL | sql.Composed, ...]:
    """Columns and data migrations added after store@1, in the order they must run.

    `ALTER TABLE` takes ACCESS EXCLUSIVE even when the column is already there, so every
    migration asks `pg_attribute` first: a restart must not queue every reader behind a
    no-op lock.
    """
    table_id = sql.Identifier(settings.table)
    documents = f"{settings.table}_documents"
    ddl: tuple[sql.SQL | sql.Composed, ...] = ()
    if not await has_column(store, "doc_len"):
        ddl += (
            sql.SQL(
                "ALTER TABLE {table} ADD COLUMN IF NOT EXISTS doc_len integer NOT NULL DEFAULT -1"
            ).format(table=table_id),
        )
    if not await has_column(store, "source_name", table=documents):
        ddl += (
            sql.SQL(
                "ALTER TABLE {documents} "
                "ADD COLUMN IF NOT EXISTS source_name text NOT NULL DEFAULT '', "
                "ADD COLUMN IF NOT EXISTS content_hash text NOT NULL DEFAULT '', "
                "ADD COLUMN IF NOT EXISTS media_type text NOT NULL DEFAULT '', "
                "ADD COLUMN IF NOT EXISTS page_count integer NOT NULL DEFAULT 0, "
                "ADD COLUMN IF NOT EXISTS attrs jsonb NOT NULL DEFAULT '{{}}'::jsonb, "
                "ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now()"
            ).format(documents=sql.Identifier(documents)),
        )
    if not await has_column(store, "title", table=documents):
        # store@5 adds the title. The canonical blocks already carry the heading, so this
        # migration fills existing rows once instead of re-OCRing a corpus; the SQL mirrors
        # `ocrrag_core.titles.normalize_title` (collapse whitespace, first title block in
        # reading order).
        ddl += (
            sql.SQL(
                "ALTER TABLE {documents} ADD COLUMN IF NOT EXISTS title text NOT NULL DEFAULT ''"
            ).format(documents=sql.Identifier(documents)),
            sql.SQL(
                r"""
                UPDATE {documents} AS d
                SET title = src.title
                FROM (
                    SELECT DISTINCT ON (ns, document_id)
                           ns, document_id,
                           regexp_replace(btrim(text), '\s+', ' ', 'g') AS title
                    FROM {blocks}
                    WHERE kind = 'title' AND btrim(text) <> ''
                    ORDER BY ns, document_id, page_no, order_idx, block_id
                ) AS src
                WHERE d.ns = src.ns
                  AND d.document_id = src.document_id
                  AND d.title = ''
                """
            ).format(
                documents=sql.Identifier(documents),
                blocks=sql.Identifier(f"{settings.table}_blocks"),
            ),
        )
    if not await has_column(store, "title_source", table=documents):
        # store@6 adds the provenance of the name and the raw OCR heading. Existing titles
        # were extracted from a `title` block, so their source is `ocr`; the block itself is
        # the heading, and the backfill copies it once (ADR-0033).
        ddl += (
            sql.SQL(
                "ALTER TABLE {documents} "
                "ADD COLUMN IF NOT EXISTS title_source text NOT NULL DEFAULT '', "
                "ADD COLUMN IF NOT EXISTS heading text NOT NULL DEFAULT '', "
                "ADD COLUMN IF NOT EXISTS origin text NOT NULL DEFAULT ''"
            ).format(documents=sql.Identifier(documents)),
            sql.SQL(
                r"""
                UPDATE {documents} AS d
                SET title_source = 'ocr', heading = d.title
                WHERE d.title <> '' AND d.title_source = ''
                """
            ).format(documents=sql.Identifier(documents)),
        )
    if not await has_column(store, "ordered", table=f"{settings.table}_pages"):
        # store@8 adds `Page.ordered`: the engine's own reading order, which a chunker
        # must not rebuild (ADR-0044, ADR-0059). Pages written before the column have no
        # such claim, so `false` is the honest default and not a guess.
        ddl += (
            sql.SQL(
                "ALTER TABLE {pages} "
                "ADD COLUMN IF NOT EXISTS ordered boolean NOT NULL DEFAULT false"
            ).format(pages=sql.Identifier(f"{settings.table}_pages")),
        )
    if not await has_column(store, "chunk_count", table=documents):
        # This migration denormalises the corpus listing (ADR-0068). The three counters are
        # written with the chunks from now on; this migration fills them once, so
        # `document_stats` can stop aggregating every chunk row.
        #
        # Rows that exist only as chunks (written before store@3) are materialised as
        # metadata rows first: the listing used to derive them from `chunks`, and the
        # denormalised read must not silently drop them.
        ddl += (
            sql.SQL(
                "ALTER TABLE {documents} "
                "ADD COLUMN IF NOT EXISTS chunk_count integer NOT NULL DEFAULT 0, "
                "ADD COLUMN IF NOT EXISTS chunk_page_from integer NOT NULL DEFAULT 0, "
                "ADD COLUMN IF NOT EXISTS chunk_page_to integer NOT NULL DEFAULT 0"
            ).format(documents=sql.Identifier(documents)),
            sql.SQL(
                """
                INSERT INTO {documents} (ns, document_id)
                SELECT c.ns, c.document_id
                FROM {table} AS c
                LEFT JOIN {documents} AS d
                       ON d.ns = c.ns AND d.document_id = c.document_id
                WHERE d.document_id IS NULL
                GROUP BY c.ns, c.document_id
                ON CONFLICT (ns, document_id) DO NOTHING
                """
            ).format(documents=sql.Identifier(documents), table=table_id),
            sql.SQL(
                """
                UPDATE {documents} AS d
                SET chunk_count = s.n,
                    chunk_page_from = s.page_from,
                    chunk_page_to = s.page_to
                FROM (
                    SELECT ns, document_id, count(*) AS n,
                           min(page_from) AS page_from, max(page_to) AS page_to
                    FROM {table}
                    GROUP BY ns, document_id
                ) AS s
                WHERE d.ns = s.ns AND d.document_id = s.document_id
                """
            ).format(documents=sql.Identifier(documents), table=table_id),
        )
    if not await has_column(store, "chunk_len_sum", table=documents):
        # PERF-05: corpus avgdl needs one number per document, not every chunk. The
        # backfill reads the same `tsv` the lexical path scores, so it does not depend
        # on `doc_len` having been backfilled first.
        ddl += (
            sql.SQL(
                "ALTER TABLE {documents} "
                "ADD COLUMN IF NOT EXISTS chunk_len_sum bigint NOT NULL DEFAULT 0"
            ).format(documents=sql.Identifier(documents)),
            sql.SQL(
                """
                UPDATE {documents} AS d
                SET chunk_len_sum = s.total
                FROM (
                    SELECT ns, document_id,
                           sum(greatest(doc_len, 0))::bigint AS total
                    FROM {table}
                    GROUP BY ns, document_id
                ) AS s
                WHERE d.ns = s.ns AND d.document_id = s.document_id
                """
            ).format(documents=sql.Identifier(documents), table=table_id),
        )
    return ddl


async def install_schema(store: PgVectorStore) -> None:
    settings = need_settings(store)
    ddl = (*_base_ddl(settings), *await _migration_ddl(store, settings), *tenancy.rls_ddl(settings))
    async with store._connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(_SCHEMA_LOCK_SQL)
        for statement in ddl:
            async with conn.cursor() as cur:
                await cur.execute(statement)
    # The column type is the only truth about the embedding space: a table created at
    # another dim keeps accepting rows of the wrong width.
    dim_stmt = sql.SQL(
        """
        SELECT format_type(a.atttypid, a.atttypmod)
        FROM pg_attribute AS a
        JOIN pg_class AS c ON c.oid = a.attrelid
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        WHERE c.relname = %s
          AND n.nspname = current_schema()
          AND a.attname = 'embedding'
          AND a.attnum > 0
          AND NOT a.attisdropped
        """
    )
    async with store._connection() as conn, conn.cursor() as cur:
        await cur.execute(dim_stmt, (table(store),))
        row = await cur.fetchone()
    stored = row[0] if row is not None and isinstance(row[0], str) else None
    dim_match = _DIM_RE.match(stored) if stored is not None else None
    actual = int(dim_match["dim"]) if dim_match else None
    if actual != settings.dim:
        raise StoreUnavailable(
            f"pgvector: table {settings.table!r} stores vector({actual}) but store.dim="
            f"{settings.dim}: use a namespace-specific table (embedding space per table)"
        )


async def has_column(store: PgVectorStore, name: str, *, table: str | None = None) -> bool:
    stmt = sql.SQL(
        """
        SELECT 1
        FROM pg_attribute AS a
        JOIN pg_class AS c ON c.oid = a.attrelid
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        WHERE c.relname = %s
          AND n.nspname = current_schema()
          AND a.attname = %s
          AND a.attnum > 0
          AND NOT a.attisdropped
        """
    )
    resolved = table if table is not None else need_settings(store).table
    async with store._connection() as conn, conn.cursor() as cur:
        await cur.execute(stmt, (resolved, name))
        return await cur.fetchone() is not None
