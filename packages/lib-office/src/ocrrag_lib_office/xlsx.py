"""XLSX parser: dual-pass values+formulas, number/date formatting, merged cells and hidden items."""

from __future__ import annotations

import datetime
import io
import math
import re
import zipfile
from typing import Any, Final

import openpyxl
from defusedxml import ElementTree as DefusedET
from ocrrag_core import Block, Page, PermanentError, TableCell, TableData, TableRow
from openpyxl.utils import column_index_from_string

from .fidelity import FidelityReport
from .security import check_zip_bomb

MAX_XLSX_CELLS: Final[int] = 1_000_000
MAX_XLSX_ROWS_PER_BLOCK: Final[int] = 1000
_DECIMALS_RE: Final = re.compile(r"\.(0+)")


def format_xlsx_value(value: Any, number_format: str | None) -> str:
    """Render an Excel cell value faithfully according to its `number_format`."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime.datetime):
        if value.hour == 0 and value.minute == 0 and value.second == 0:
            return value.date().isoformat()
        return value.replace(microsecond=0).isoformat(sep=" ")
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, datetime.time):
        return value.replace(microsecond=0).isoformat()
    if isinstance(value, int):
        fmt = number_format or ""
        if "%" in fmt:
            return f"{value * 100}%"
        return str(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return ""
        fmt = number_format or "General"
        if "%" in fmt:
            dec_match = _DECIMALS_RE.search(fmt)
            places = len(dec_match.group(1)) if dec_match else 2
            pct = round(value * 100.0, places)
            if pct == int(pct) and not dec_match:
                return f"{int(pct)}%"
            formatted = (
                f"{pct:.{places}f}".rstrip("0").rstrip(".")
                if not dec_match
                else f"{pct:.{places}f}"
            )
            return f"{formatted}%"
        dec_match = _DECIMALS_RE.search(fmt)
        if dec_match and fmt.lower() != "general":
            places = min(len(dec_match.group(1)), 8)
            return f"{value:.{places}f}"
        if value.is_integer():
            return str(int(value))
        return f"{value:.10g}"
    return str(value).strip()


def _inspect_xlsx_archive(
    data: bytes,
    report: FidelityReport | None,
) -> list[str]:
    """Count charts/comments/images in the XLSX archive and extract drawing alt-texts."""
    figure_alts: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        charts = sum(1 for n in names if n.startswith("xl/charts/chart") and n.endswith(".xml"))
        if charts and report is not None:
            report.dropped_charts += charts

        for name in names:
            if name.startswith("xl/comments") and name.endswith(".xml") and report is not None:
                root = DefusedET.fromstring(zf.read(name))
                for el in root.iter():
                    if str(el.tag).endswith("comment"):
                        report.dropped_comments += 1
            elif name.startswith("xl/drawings/drawing") and name.endswith(".xml"):
                root = DefusedET.fromstring(zf.read(name))
                has_pic = False
                alts: list[str] = []
                for el in root.iter():
                    tag = str(el.tag)
                    if tag.endswith("pic"):
                        has_pic = True
                    elif tag.endswith("cNvPr"):
                        descr = str(el.attrib.get("descr") or "").strip()
                        if descr:
                            alts.append(descr)
                if has_pic:
                    if alts:
                        figure_alts.extend(alts)
                    elif report is not None:
                        report.dropped_images += 1
    return figure_alts


def parse_xlsx(
    data: bytes,
    doc_id: str,
    report: FidelityReport | None = None,
    *,
    rows_per_block: int = MAX_XLSX_ROWS_PER_BLOCK,
) -> list[Page]:
    """Parse XLSX bytes with cached+formula dual pass, merged spans and hidden item counters."""
    check_zip_bomb(data)
    figure_alts = _inspect_xlsx_archive(data, report)

    wb_val = openpyxl.load_workbook(filename=io.BytesIO(data), read_only=False, data_only=True)
    wb_fml = openpyxl.load_workbook(filename=io.BytesIO(data), read_only=False, data_only=False)

    pages: list[Page] = []
    total_cells = 0
    try:
        for ws_val, ws_fml in zip(wb_val.worksheets, wb_fml.worksheets, strict=True):
            if getattr(ws_val, "sheet_state", "visible") != "visible":
                if report is not None:
                    report.dropped_hidden_sheets += 1
                continue

            page_idx = len(pages)
            blocks: list[Block] = []
            block_idx = 0

            sheet_title = ws_val.title.strip() if ws_val.title else ""
            if sheet_title:
                blocks.append(
                    Block(
                        id=f"{doc_id}-p{page_idx}-b{block_idx}",
                        type="title",
                        text=sheet_title,
                    )
                )
                block_idx += 1

            max_row = ws_val.max_row or 0
            max_col = ws_val.max_column or 0
            if max_row * max_col > MAX_XLSX_CELLS:
                raise PermanentError(
                    f"XLSX cell budget exceeded on sheet {sheet_title!r}: "
                    f"{max_row * max_col} > {MAX_XLSX_CELLS}"
                )
            total_cells += max_row * max_col
            if total_cells > MAX_XLSX_CELLS:
                raise PermanentError(f"XLSX total cell budget exceeded: > {MAX_XLSX_CELLS}")

            # Hidden rows and columns (1-based indices)
            hidden_rows: set[int] = {
                r_idx
                for r_idx, dim in ws_val.row_dimensions.items()
                if getattr(dim, "hidden", False)
            }
            hidden_cols: set[int] = set()
            for col_key, col_dim in ws_val.column_dimensions.items():
                if not getattr(col_dim, "hidden", False):
                    continue
                # `group("B", "D", hidden=True)` stores one entry keyed "B"
                # with min/max covering the whole range: expand it.
                lo = getattr(col_dim, "min", None)
                hi = getattr(col_dim, "max", None)
                if isinstance(lo, int) and isinstance(hi, int) and lo >= 1 and hi >= lo:
                    hidden_cols.update(range(lo, hi + 1))
                    continue
                try:
                    hidden_cols.add(column_index_from_string(str(col_key)))
                except ValueError:
                    # Range key (e.g. "B:D") without min/max: hide at least its start.
                    head = str(col_key).split(":", 1)[0].strip()
                    try:
                        hidden_cols.add(column_index_from_string(head))
                    except ValueError:
                        continue

            if report is not None:
                report.dropped_hidden_rows += len(hidden_rows)
                report.dropped_hidden_cols += len(hidden_cols)

            # Merged cell ranges: top-left -> (rowspan, colspan), rest -> covered
            merge_origins: dict[tuple[int, int], tuple[int, int]] = {}
            covered_cells: set[tuple[int, int]] = set()
            for rng in ws_val.merged_cells.ranges:
                r_span = rng.max_row - rng.min_row + 1
                c_span = rng.max_col - rng.min_col + 1
                merge_origins[(rng.min_row, rng.min_col)] = (r_span, c_span)
                for rr in range(rng.min_row, rng.max_row + 1):
                    for cc in range(rng.min_col, rng.max_col + 1):
                        if (rr, cc) != (rng.min_row, rng.min_col):
                            covered_cells.add((rr, cc))

            extracted_rows: list[list[tuple[str, int, int]]] = []
            for r_idx in range(1, max_row + 1):
                if r_idx in hidden_rows:
                    continue
                row_spec: list[tuple[str, int, int]] = []
                row_has_content = False
                for c_idx in range(1, max_col + 1):
                    if c_idx in hidden_cols or (r_idx, c_idx) in covered_cells:
                        continue
                    cell_v = ws_val.cell(row=r_idx, column=c_idx)
                    cell_f = ws_fml.cell(row=r_idx, column=c_idx)
                    raw_f = cell_f.value
                    is_formula = isinstance(raw_f, str) and raw_f.startswith("=")
                    if is_formula and report is not None:
                        report.formula_cells += 1

                    if cell_v.value is not None:
                        txt = format_xlsx_value(cell_v.value, cell_v.number_format)
                    elif is_formula and isinstance(raw_f, str):
                        txt = raw_f.strip()
                        if report is not None:
                            report.formula_cached_missing += 1
                    else:
                        txt = ""

                    if txt:
                        row_has_content = True
                    r_span, c_span = merge_origins.get((r_idx, c_idx), (1, 1))
                    row_spec.append((txt, r_span, c_span))

                if row_has_content or any(rs > 1 or cs > 1 for _, rs, cs in row_spec):
                    # Trim trailing empty unmerged cells if consistent
                    extracted_rows.append(row_spec)

            if extracted_rows:
                has_header = len(extracted_rows) >= 2 and any(
                    txt for txt, _, _ in extracted_rows[0]
                )
                header_row = (
                    TableRow(
                        cells=tuple(
                            TableCell(text=txt, rowspan=rs, colspan=cs, header=True)
                            for txt, rs, cs in extracted_rows[0]
                        )
                    )
                    if has_header
                    else None
                )
                body_source = extracted_rows[1:] if has_header else extracted_rows
                body_rows = [
                    TableRow(
                        cells=tuple(
                            TableCell(text=txt, rowspan=rs, colspan=cs, header=False)
                            for txt, rs, cs in r_spec
                        )
                    )
                    for r_spec in body_source
                ]

                step = max(1, rows_per_block)
                if not body_rows and header_row is not None:
                    td = TableData(rows=(header_row,))
                    blocks.append(
                        Block(
                            id=f"{doc_id}-p{page_idx}-b{block_idx}",
                            type="table",
                            text=td.text(),
                            tables=(td,),
                        )
                    )
                    block_idx += 1
                else:
                    for offset in range(0, len(body_rows), step):
                        part_rows = body_rows[offset : offset + step]
                        rows_tuple = (
                            (header_row, *part_rows) if header_row is not None else tuple(part_rows)
                        )
                        td = TableData(rows=rows_tuple)
                        blocks.append(
                            Block(
                                id=f"{doc_id}-p{page_idx}-b{block_idx}",
                                type="table",
                                text=td.text(),
                                tables=(td,),
                            )
                        )
                        block_idx += 1

            if page_idx == 0:
                for alt in figure_alts:
                    blocks.append(
                        Block(
                            id=f"{doc_id}-p{page_idx}-b{block_idx}",
                            type="figure",
                            text=alt,
                        )
                    )
                    block_idx += 1

            pages.append(Page(index=page_idx, ordered=True, blocks=tuple(blocks)))
    finally:
        wb_val.close()
        wb_fml.close()

    if not pages:
        return [Page(index=0, ordered=True, blocks=())]
    return pages
