"""Canonical document graph: pages, blocks, tables and cells.

The chunk table is the searchable projection; these tables are the OCR result itself. Reading
and writing them is one reason to change (the canonical IR), separate from chunk CRUD and from
the DDL that creates them. A failed write must leave neither half a document nor orphan pages
(ADR-0031), so every function here runs inside the caller's transaction.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from ocrrag_core.types import Document
from psycopg import AsyncCursor, sql

from . import schema
from .mapping import pages

if TYPE_CHECKING:
    from .store import PgVectorStore


def _page_window(page_from: int | None, page_to: int | None) -> tuple[sql.Composable, list[int]]:
    """The optional inclusive page filter shared by the four canonical tables."""
    clauses: list[sql.Composable] = []
    values: list[int] = []
    if page_from is not None:
        clauses.append(sql.SQL("page_no >= %s"))
        values.append(page_from)
    if page_to is not None:
        clauses.append(sql.SQL("page_no <= %s"))
        values.append(page_to)
    if not clauses:
        return sql.SQL(""), values
    return sql.SQL(" AND ") + sql.SQL(" AND ").join(clauses), values


async def document(
    store: PgVectorStore,
    ns: str,
    document_id: str,
    *,
    page_from: int | None = None,
    page_to: int | None = None,
) -> Document | None:
    """Reassemble pages, typed blocks and structured tables from the canonical rows.

    `page_from`/`page_to` keep a reader from loading a whole scan when it opens one page
    (PERF-12); the metadata read still returns the document, only the page graph is cut.
    """
    window, window_values = _page_window(page_from, page_to)
    sql_document = sql.SQL(
        """
        SELECT source, source_name, content_hash, media_type, attrs, page_count, title,
               title_source, heading, origin
        FROM {documents}
        WHERE ns = %s AND document_id = %s
        """
    ).format(documents=sql.Identifier(schema.documents_table(store)))
    sql_pages = sql.SQL(
        "SELECT page_no, width, height, ordered FROM {pages} "
        "WHERE ns = %s AND document_id = %s{window} ORDER BY page_no"
    ).format(pages=sql.Identifier(schema.pages_table(store)), window=window)
    sql_blocks = sql.SQL(
        """
        SELECT block_id, page_no, kind, text, bbox, confidence
        FROM {blocks}
        WHERE ns = %s AND document_id = %s{window}
        ORDER BY page_no, order_idx, block_id
        """
    ).format(blocks=sql.Identifier(schema.blocks_table(store)), window=window)
    sql_tables = sql.SQL(
        "SELECT table_id, table_no, page_no, block_id FROM {tables} "
        "WHERE ns = %s AND document_id = %s{window} ORDER BY page_no, table_no"
    ).format(tables=sql.Identifier(schema.tables_table(store)), window=window)
    sql_cells = sql.SQL(
        """
        SELECT table_id, row_no, col_no, rowspan, colspan, header, text
        FROM {cells}
        WHERE ns = %s AND document_id = %s
          AND table_id IN (
              SELECT table_id FROM {tables}
              WHERE ns = %s AND document_id = %s{window}
          )
        ORDER BY table_id, row_no, col_no
        """
    ).format(
        cells=sql.Identifier(schema.cells_table(store)),
        tables=sql.Identifier(schema.tables_table(store)),
        window=window,
    )
    async with store._connection() as conn, conn.cursor() as cur:
        await cur.execute(sql_document, (ns, document_id))
        meta = await cur.fetchone()
        if meta is None or int(meta[5]) == 0:
            # A metadata row without pages is a chunk-only document: there is no
            # canonical text to return, and inventing an empty one would hide that.
            return None
        await cur.execute(sql_pages, (ns, document_id, *window_values))
        page_rows = await cur.fetchall()
        await cur.execute(sql_blocks, (ns, document_id, *window_values))
        block_rows = await cur.fetchall()
        await cur.execute(sql_tables, (ns, document_id, *window_values))
        table_rows = await cur.fetchall()
        await cur.execute(sql_cells, (ns, document_id, ns, document_id, *window_values))
        cell_rows = await cur.fetchall()
    return Document(
        id=document_id,
        source=str(meta[0]),
        source_name=str(meta[1]),
        content_hash=str(meta[2]),
        media_type=str(meta[3]),
        attrs={str(key): str(value) for key, value in dict(meta[4] or {}).items()},
        title=str(meta[6]),
        title_source=str(meta[7]),  # type: ignore[arg-type]
        heading=str(meta[8]),
        origin=str(meta[9]),  # type: ignore[arg-type]
        pages=pages(page_rows, block_rows, table_rows, cell_rows),
    )


async def delete_canonical(
    store: PgVectorStore, cur: AsyncCursor[Any], ns: str, document_id: str
) -> None:
    """The canonical graph is deleted with the chunks: no orphan page survives."""
    for table in schema.canonical_tables(store):
        await cur.execute(
            sql.SQL("DELETE FROM {table} WHERE ns = %s AND document_id = %s").format(
                table=sql.Identifier(table)
            ),
            (ns, document_id),
        )


def _canonical_rows(
    ns: str, document: Document
) -> tuple[
    list[tuple[Any, ...]],
    list[tuple[Any, ...]],
    list[tuple[Any, ...]],
    list[tuple[Any, ...]],
]:
    """Flatten the IR into the four executemany batches, in dependency order."""
    pages_: list[tuple[Any, ...]] = []
    blocks_: list[tuple[Any, ...]] = []
    tables_: list[tuple[Any, ...]] = []
    cells_: list[tuple[Any, ...]] = []
    for page in document.pages:
        pages_.append(
            (ns, document.id, page.index, page.width, page.height, page.text, page.ordered)
        )
        for order, block in enumerate(page.blocks):
            blocks_.append(
                (
                    ns,
                    document.id,
                    block.id,
                    page.index,
                    order,
                    block.type,
                    block.text,
                    json.dumps(block.bbox.model_dump()) if block.bbox else None,
                    block.confidence,
                )
            )
            for table_no, table in enumerate(block.tables):
                table_id = f"{block.id}#{table_no}"
                tables_.append(
                    (
                        ns,
                        document.id,
                        table_id,
                        table_no,
                        page.index,
                        block.id,
                        table.n_rows,
                        table.n_cols,
                    )
                )
                for row_no, row in enumerate(table.rows):
                    for col_no, cell in enumerate(row.cells):
                        cells_.append(
                            (
                                ns,
                                document.id,
                                table_id,
                                row_no,
                                col_no,
                                cell.rowspan,
                                cell.colspan,
                                cell.header,
                                cell.text,
                            )
                        )
    return pages_, blocks_, tables_, cells_


async def write_document(
    store: PgVectorStore, cur: AsyncCursor[Any], ns: str, document: Document
) -> None:
    """Metadata, pages, blocks, tables and cells, all inside the caller's transaction."""
    await cur.execute(
        sql.SQL(
            """
            INSERT INTO {documents} (
                ns, document_id, source, source_name, content_hash, media_type,
                page_count, title, title_source, heading, origin, attrs
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
            ON CONFLICT (ns, document_id) DO UPDATE SET
                source = EXCLUDED.source,
                source_name = EXCLUDED.source_name,
                content_hash = EXCLUDED.content_hash,
                media_type = EXCLUDED.media_type,
                page_count = EXCLUDED.page_count,
                title = EXCLUDED.title,
                title_source = EXCLUDED.title_source,
                heading = EXCLUDED.heading,
                origin = EXCLUDED.origin,
                attrs = EXCLUDED.attrs
            """
        ).format(documents=sql.Identifier(schema.documents_table(store))),
        (
            ns,
            document.id,
            document.source,
            document.source_name,
            document.content_hash,
            document.media_type,
            len(document.pages),
            document.title,
            document.title_source,
            document.heading,
            document.origin,
            json.dumps(dict(document.attrs), ensure_ascii=False),
        ),
    )
    pages_, blocks_, tables_, cells_ = _canonical_rows(ns, document)
    if pages_:
        await cur.executemany(
            sql.SQL(
                "INSERT INTO {pages} "
                "(ns, document_id, page_no, width, height, text, ordered) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)"
            ).format(pages=sql.Identifier(schema.pages_table(store))),
            pages_,
        )
    if blocks_:
        await cur.executemany(
            sql.SQL(
                """
                INSERT INTO {blocks} (
                    ns, document_id, block_id, page_no, order_idx, kind, text, bbox,
                    confidence
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                """
            ).format(blocks=sql.Identifier(schema.blocks_table(store))),
            blocks_,
        )
    if tables_:
        await cur.executemany(
            sql.SQL(
                """
                INSERT INTO {tables} (
                    ns, document_id, table_id, table_no, page_no, block_id, n_rows,
                    n_cols
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """
            ).format(tables=sql.Identifier(schema.tables_table(store))),
            tables_,
        )
    if cells_:
        await cur.executemany(
            sql.SQL(
                """
                INSERT INTO {cells} (
                    ns, document_id, table_id, row_no, col_no, rowspan, colspan,
                    header, text
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """
            ).format(cells=sql.Identifier(schema.cells_table(store))),
            cells_,
        )
