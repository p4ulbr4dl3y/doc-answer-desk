"""Row <-> core IR mapping for the pgvector store.

One place converts between psycopg rows and the frozen types of `ocrrag_core.types`, and one
place turns a `StoreFilter` and a vector into SQL parameters. Keeping both here means a change
to the IR or to the on-disk column order is a single edit, not a hunt through every query.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from datetime import UTC
from typing import TYPE_CHECKING, Any

from ocrrag_core import refine_type
from ocrrag_core.types import (
    BBox,
    Block,
    Chunk,
    ChunkVec,
    DocumentStat,
    Hit,
    Page,
    ScoreKind,
    StoreFilter,
    TableCell,
    TableData,
    TableRow,
)
from psycopg import sql

if TYPE_CHECKING:
    from .store import PgVectorStore


def rows(store: PgVectorStore, ns: str, items: Sequence[ChunkVec]) -> list[tuple[Any, ...]]:
    return [row(store, ns, item) for item in items]


def row(store: PgVectorStore, ns: str, item: ChunkVec) -> tuple[Any, ...]:
    chunk = item.chunk
    vector = vector_literal(store, item.embedding)
    return (
        ns,
        chunk.id,
        chunk.document_id,
        chunk.text,
        chunk.page_from,
        chunk.page_to,
        chunk.order,
        list(chunk.block_ids),
        json.dumps(dict(chunk.attrs), ensure_ascii=False),
        vector,
        chunk.text,
        chunk.text,
    )


def where(ns: str, flt: StoreFilter | None) -> tuple[sql.Composable, list[Any]]:
    clauses = [sql.SQL("c.ns = %s")]
    params: list[Any] = [ns]
    if flt is not None:
        if flt.document_ids:
            clauses.append(sql.SQL("c.document_id = ANY(%s)"))
            params.append(list(flt.document_ids))
        if flt.attrs:
            rest = {key: value for key, value in flt.attrs.items() if key != "owner"}
            if rest:
                clauses.append(sql.SQL("c.attrs @> %s::jsonb"))
                params.append(json.dumps(rest, ensure_ascii=False))
            if "owner" in flt.attrs:
                # ADR-0075: the reserved tenancy key matches the fenced owner and
                # the public mark. The server is the only writer of this key
                # (`merge_owner_filter`), so no caller can smuggle a wider value
                # in; RLS stays the second layer, never the widener.
                clauses.append(sql.SQL("(c.attrs ->> 'owner' = %s OR c.attrs ->> 'owner' = '*')"))
                params.append(flt.attrs["owner"])
    return sql.SQL(" AND ").join(clauses), params


def vector_literal(store: PgVectorStore, vec: Sequence[float]) -> str:
    if len(vec) != store.dim:
        raise ValueError(f"vector dim {len(vec)} != store dim {store.dim}")
    parts = []
    for value in vec:
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("embedding contains a non-finite value")
        parts.append(repr(number))
    return "[" + ",".join(parts) + "]"


def hit(row: tuple[Any, ...], score_kind: ScoreKind) -> Hit:
    """A chunk row plus its document's uri: `Hit.source` is an address, not a stage name."""
    return Hit(
        chunk=chunk(row[:8]),
        score=float(row[8]),
        score_kind=score_kind,
        source=str(row[9] or ""),
    )


def chunk(row: tuple[Any, ...]) -> Chunk:
    chunk_id, document_id, text, page_from, page_to, order_idx, block_ids, attrs = row
    return Chunk(
        id=str(chunk_id),
        document_id=str(document_id),
        text=str(text),
        order=int(order_idx),
        page_from=int(page_from),
        page_to=int(page_to),
        block_ids=tuple(str(item) for item in block_ids or ()),
        attrs={str(key): str(value) for key, value in dict(attrs or {}).items()},
    )


def pages(
    page_rows: Sequence[tuple[Any, ...]],
    block_rows: Sequence[tuple[Any, ...]],
    table_rows: Sequence[tuple[Any, ...]],
    cell_rows: Sequence[tuple[Any, ...]],
) -> tuple[Page, ...]:
    """Join the four canonical reads into the IR, preserving stored order.

    Reading is one query per level, not a join: a join over blocks x cells would
    multiply a two-cell row by its page's block count and lose the order it implies.
    """
    cells_by_table: dict[str, dict[int, list[TableCell]]] = {}
    for table_id, row_no, _col_no, rowspan, colspan, header, text in cell_rows:
        cells_by_table.setdefault(str(table_id), {}).setdefault(int(row_no), []).append(
            TableCell(
                text=str(text),
                rowspan=int(rowspan),
                colspan=int(colspan),
                header=bool(header),
            )
        )
    tables_by_block: dict[tuple[int, str], list[TableData]] = {}
    for table_id, _table_no, page_no, block_id in table_rows:
        rows_ = cells_by_table.get(str(table_id), {})
        tables_by_block.setdefault((int(page_no), str(block_id)), []).append(
            TableData(
                rows=tuple(TableRow(cells=tuple(cells)) for _row, cells in sorted(rows_.items()))
            )
        )
    blocks_by_page: dict[int, list[Block]] = {}
    for block_id, page_no, kind, text, bbox, confidence in block_rows:
        blocks_by_page.setdefault(int(page_no), []).append(
            Block(
                id=str(block_id),
                type=refine_type(str(kind), str(text)),  # type: ignore[arg-type]
                text=str(text),
                bbox=BBox(**dict(bbox)) if bbox else None,
                confidence=float(confidence),
                tables=tuple(tables_by_block.get((int(page_no), str(block_id)), ())),
            )
        )
    return tuple(
        Page(
            index=int(page_no),
            width=int(width),
            height=int(height),
            blocks=tuple(blocks_by_page.get(int(page_no), ())),
            ordered=bool(ordered),
        )
        for page_no, width, height, ordered in page_rows
    )


def document_stat(row: tuple[Any, ...]) -> DocumentStat:
    """One row of the grouped corpus listing (`document_stats`)."""
    return DocumentStat(
        document_id=row[0],
        chunks=int(row[1]),
        page_from=int(row[2]),
        page_to=int(row[3]),
        source=str(row[4]),
        source_name=str(row[5]),
        content_hash=str(row[6]),
        title=str(row[7]),
        title_source=str(row[8]),  # type: ignore[arg-type]
        heading=str(row[9]),
        origin=str(row[10]),  # type: ignore[arg-type]
        attrs={str(key): str(value) for key, value in dict(row[11] or {}).items()},
        page_count=int(row[12]),
        # The session's time zone decides the offset psycopg hands back; the port speaks UTC.
        added_at=row[13].astimezone(UTC),
    )
