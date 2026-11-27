"""Render TableData structures to canonical HTML."""

from __future__ import annotations

from collections.abc import Sequence

from ocrrag_core.types import TableData


def render_tables_to_html(tables: Sequence[TableData]) -> str:
    """Render TableData structures to canonical HTML with thead/tbody, colspan, and rowspan."""
    parts: list[str] = []
    for table in tables:
        if not table.rows:
            continue
        header_rows: list[str] = []
        body_rows: list[str] = []
        for row in table.rows:
            cells_html: list[str] = []
            row_is_header = any(cell.header for cell in row.cells)
            for cell in row.cells:
                tag = "th" if cell.header else "td"
                attrs: list[str] = []
                if cell.colspan > 1:
                    attrs.append(f'colspan="{cell.colspan}"')
                if cell.rowspan > 1:
                    attrs.append(f'rowspan="{cell.rowspan}"')
                attr_str = (" " + " ".join(attrs)) if attrs else ""
                cells_html.append(f"<{tag}{attr_str}>{cell.text}</{tag}>")
            row_html = f"<tr>{''.join(cells_html)}</tr>"
            if row_is_header and not body_rows:
                header_rows.append(row_html)
            else:
                body_rows.append(row_html)
        table_html = ["<table>"]
        if header_rows:
            table_html.append(f"<thead>{''.join(header_rows)}</thead>")
        if body_rows:
            table_html.append(f"<tbody>{''.join(body_rows)}</tbody>")
        elif not header_rows:
            table_html.append("<tbody></tbody>")
        table_html.append("</table>")
        parts.append("".join(table_html))
    return "\n\n".join(parts)


__all__ = ["render_tables_to_html"]
