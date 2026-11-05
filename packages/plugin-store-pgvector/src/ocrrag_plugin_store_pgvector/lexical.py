"""BM25 over the tsvector the store already keeps (ADR-0012).

The analyzer is the table's `russian` config, so there is no second tokenizer to drift from
the index; frequencies come from `ts_stat` on the same row, document lengths from `doc_len`.
Nothing here writes chunks except the one-time `doc_len` backfill for pre-BM25 rows.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ocrrag_core.types import Hit, StoreFilter
from psycopg import AsyncConnection, sql

from . import mapping, schema

if TYPE_CHECKING:
    from .store import PgVectorStore

# BM25 with real IDF and term-frequency saturation, unlike `ts_rank_cd`, which ranks by cover
# density (ADR-0012 keeps `bm25` for exactly this).
#
# Query semantics: the terms of a question are alternatives, not requirements.
# `plainto_tsquery` joins them with `&`, so a natural-language question demanded one chunk
# with every term and matched almost nothing
# (docs/experiments/2026-10-30-lexical-or-semantics.md). Here the query is built from the
# lexemes the analyzer already produced and joined with `|`.
#
# `quote_literal` is not cosmetic: re-parsing unquoted lexemes through `to_tsquery` applies
# the analyzer again and turns `369,9520` into the phrase `'369' <-> '9520'`, tightening the
# query. A question of stop-words only leaves `string_agg` empty, the cast yields NULL,
# `tsv @@ NULL` is NULL, and the statement returns no rows instead of failing with a syntax
# error.
_LEXICAL_SQL = sql.SQL(
    """
    WITH scope AS MATERIALIZED (
        SELECT %s::text AS ns,
               tsvector_to_array(to_tsvector('russian', %s::text)) AS terms
    ),
    tsq AS MATERIALIZED (
        SELECT (
            SELECT string_agg(quote_literal(lexeme), ' | ')
            FROM scope, unnest(scope.terms) AS lexeme
        )::tsquery AS query
    ),
    stats AS MATERIALIZED (
        -- One row per document, not one per chunk (PERF-05): the counters are kept
        -- with the chunks (ADR-0068) and this scan is over the smaller side table.
        SELECT coalesce(sum(chunk_count), 0)::float AS docs,
               coalesce(sum(chunk_len_sum), 0)::float
                   / NULLIF(sum(chunk_count), 0)::float AS avgdl
        FROM {documents}
        WHERE ns = %s
    ),
    df AS (
        -- Document frequency for the query's terms in one pass over the namespace,
        -- instead of one `ts_stat` subquery per term.
        SELECT s.word AS term, s.ndoc::float AS docs
        FROM ts_stat({ts_stats}) AS s
        WHERE EXISTS (SELECT 1 FROM scope WHERE s.word = ANY(scope.terms))
    ),
    matched AS MATERIALIZED (
        -- A cheap cover-density rank picks the candidate window; exact BM25 runs only
        -- on those rows. Without a cap a common term hands `ts_stat` every match (PERF-05).
        SELECT c.chunk_id, c.doc_len
        FROM {table} AS c, tsq
        WHERE c.tsv @@ tsq.query AND {where}
        ORDER BY ts_rank_cd(c.tsv, tsq.query) DESC, c.chunk_id
        LIMIT %s
    ),
    tf AS (
        -- `ts_stat` is per chunk, but only for the capped window, not every match.
        SELECT m.chunk_id, s.word AS term, s.nentry::float AS tf
        FROM matched AS m
        CROSS JOIN scope
        CROSS JOIN LATERAL ts_stat(
            format(
                'SELECT tsv FROM {table} WHERE ns = %%L AND chunk_id = %%L',
                scope.ns, m.chunk_id
            )
        ) AS s
        WHERE s.word = ANY(scope.terms)
    ),
    scored AS (
        SELECT m.chunk_id,
               sum(
                   ln(1 + (st.docs - df.docs + 0.5) / (df.docs + 0.5))
                   * tf.tf * (%s + 1)
                   / (tf.tf + %s * (1 - %s + %s * m.doc_len / NULLIF(st.avgdl, 0)))
               ) AS score
        FROM matched AS m
        JOIN tf ON tf.chunk_id = m.chunk_id
        JOIN df ON df.term = tf.term
        CROSS JOIN stats AS st
        GROUP BY m.chunk_id
    ),
    best AS (
        SELECT chunk_id, score FROM scored ORDER BY score DESC, chunk_id LIMIT %s
    )
    SELECT c.chunk_id, c.document_id, c.text, c.page_from, c.page_to, c.order_idx,
           c.block_ids, c.attrs, best.score, coalesce(d.source, '') AS source
    FROM best
    JOIN {table} AS c ON c.ns = %s AND c.chunk_id = best.chunk_id
    LEFT JOIN {documents} AS d ON d.ns = c.ns AND d.document_id = c.document_id
    ORDER BY best.score DESC, best.chunk_id
    """
)

# Rows written before BM25 carry `doc_len = -1`; one statement fixes a whole namespace with the
# same `tsv` the index keeps, so the numbers stay consistent with `ts_stat` at query time.
_BACKFILL_SQL = sql.SQL(
    """
    UPDATE {table} AS c
    SET doc_len = coalesce(
        (
            SELECT sum(s.nentry)
            FROM ts_stat(
                format(
                    'SELECT tsv FROM {table} WHERE ns = %%L AND chunk_id = %%L',
                    %s::text, c.chunk_id
                )
            ) AS s
        ),
        0
    )
    WHERE c.ns = %s AND c.doc_len < 0
    """
)

# `chunk_len_sum` keeps corpus avgdl off the chunk table; a one-time `doc_len` backfill
# must refresh it for the documents it touched.
_REFRESH_LEN_SQL = sql.SQL(
    """
    UPDATE {documents} AS d
    SET chunk_len_sum = s.total
    FROM (
        SELECT ns, document_id, coalesce(sum(doc_len), 0)::bigint AS total
        FROM {table}
        WHERE ns = %s
        GROUP BY ns, document_id
    ) AS s
    WHERE d.ns = s.ns AND d.document_id = s.document_id
    """
)


async def search_lexical(
    store: PgVectorStore,
    ns: str,
    query: str,
    k: int,
    flt: StoreFilter | None = None,
) -> list[Hit]:
    if k <= 0 or not query.strip():
        return []
    settings = store._need_settings()
    where, params = mapping.where(ns, flt)
    # `ts_stat` takes its query as a text literal, not as a parameter. Both the table
    # name and the namespace go through psycopg's quoting, never string concatenation.
    table_name = sql.Identifier(schema.table(store)).as_string(None)
    ns_name = sql.Literal(ns).as_string(None)
    ts_stats = sql.Literal(f"SELECT tsv FROM {table_name} WHERE ns = {ns_name}")
    stmt = _LEXICAL_SQL.format(
        table=sql.Identifier(schema.table(store)),
        documents=sql.Identifier(schema.documents_table(store)),
        where=where,
        ts_stats=ts_stats,
    )
    async with store._connection() as conn, conn.cursor() as cur:
        await backfill_doc_len(store, conn, ns)
        # Order follows the statement: scope, corpus stats, the `where` clause, BM25
        # weights, the limit of the scored set, then the namespace for the final fetch.
        await cur.execute(
            stmt,
            [
                ns,
                query,
                ns,
                *params,
                max(k * 100, 1000),
                settings.bm25_k1,
                settings.bm25_k1,
                settings.bm25_b,
                settings.bm25_b,
                k,
                ns,
            ],
        )
        rows = await cur.fetchall()
    return [mapping.hit(row, "bm25") for row in rows]


async def backfill_doc_len(store: PgVectorStore, conn: AsyncConnection[Any], ns: str) -> None:
    """Rows written before BM25 carry `doc_len = -1`; score them, do not guess.

    The backfill runs at most once per namespace: after it, every row has a length and
    the guard query is a cheap indexed miss. Same analyzer and same `tsv` as the index,
    so the number cannot drift from what `ts_stat` reports at query time.
    """
    insert = _BACKFILL_SQL.format(table=sql.Identifier(schema.table(store)))
    async with conn.cursor() as cur:
        await cur.execute(
            sql.SQL("SELECT 1 FROM {table} WHERE ns = %s AND doc_len < 0 LIMIT 1").format(
                table=sql.Identifier(schema.table(store))
            ),
            (ns,),
        )
        if await cur.fetchone() is None:
            return
        await cur.execute(insert, (ns, ns))
        await cur.execute(
            _REFRESH_LEN_SQL.format(
                documents=sql.Identifier(schema.documents_table(store)),
                table=sql.Identifier(schema.table(store)),
            ),
            (ns,),
        )


async def count_lexical(store: PgVectorStore, ns: str) -> int:
    """Every row carries a tsvector, so the lexical index cannot drift from the store."""
    return await store.count(ns)
