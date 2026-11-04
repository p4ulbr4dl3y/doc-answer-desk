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
        SELECT count(*)::float AS docs,
               coalesce(avg(c.doc_len), 0)::float AS avgdl
        FROM {table} AS c, scope
        WHERE c.ns = scope.ns
    ),
    df AS (
        SELECT term,
               (
                   SELECT count(*)::float
                   FROM {table} AS c, scope
                   WHERE c.ns = scope.ns AND c.tsv @@ quote_literal(term)::tsquery
               ) AS docs
        FROM scope, unnest(scope.terms) AS term
    ),
    matched AS MATERIALIZED (
        -- Only the id and the length: `text` of every match would be megabytes of heap for a
        -- ten-term question. The final join fetches the columns of the k rows we return.
        SELECT c.chunk_id, c.doc_len
        FROM {table} AS c, tsq
        WHERE c.tsv @@ tsq.query AND {where}
    ),
    tf AS (
        SELECT m.chunk_id, s.word, s.nentry::float AS tf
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
        JOIN df ON df.term = tf.word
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
    stmt = _LEXICAL_SQL.format(
        table=sql.Identifier(schema.table(store)),
        documents=sql.Identifier(schema.documents_table(store)),
        where=where,
    )
    async with store._connection() as conn, conn.cursor() as cur:
        await backfill_doc_len(store, conn, ns)
        # Order follows the statement: scope, the `where` clause, BM25 weights, the limit
        # of the scored set, then the namespace for the final row fetch.
        await cur.execute(
            stmt,
            [
                ns,
                query,
                *params,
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


async def count_lexical(store: PgVectorStore, ns: str) -> int:
    """Every row carries a tsvector, so the lexical index cannot drift from the store."""
    return await store.count(ns)
