"""Read a table as a grid, then take a question straight out of one cell.

The corpus stores every table twice: as the OCR's HTML, flattened into chunk text, and as
`metal_chunks_*_cells` — a real grid with `rowspan`, `colspan` and a `header` flag. The text loses
the column a number belongs to; the grid does not. So a table question is built from the cell, not
looked up in prose:

* a **band** row — one cell spanning the whole width, `2024 год` — names the columns under it,
* a **header** row names the columns,
* a **data** row has a label on the left and values to the right of it.

A row qualifies only when exactly one thing answers it: one label, one column path, one value.
Anything ambiguous stays out, because a training row that two cells can satisfy teaches nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

MERGE = "\u00ab\u00bb"  # a cell covered by another cell's span: not empty, not data
MAX_VALUE = 60


@dataclass(frozen=True)
class Cell:
    row: int
    col: int
    rowspan: int = 1
    colspan: int = 1
    header: bool = False
    text: str = ""


@dataclass(frozen=True)
class TableRow:
    """One verifiable question: an anchor cell, its label, and the path that names its column."""

    row: int
    col: int
    label: str
    path: tuple[str, ...]
    value: str

    @property
    def question(self) -> str:
        where = " / ".join(self.path) if self.path else ""
        if where:
            return f"Какое значение указано в строке «{self.label}» по показателю «{where}»?"
        return f"Какое значение указано в строке «{self.label}»?"


def grid(cells: list[Cell], n_rows: int, n_cols: int) -> list[list[str]]:
    """Placed text where a cell starts, `MERGE` where an earlier cell covers it, `''` if nobody."""
    grid = [["" for _ in range(n_cols)] for _ in range(n_rows)]
    for cell in cells:
        if not (0 <= cell.row < n_rows and 0 <= cell.col < n_cols):
            continue
        grid[cell.row][cell.col] = cell.text.strip()
        for row in range(cell.row, min(cell.row + cell.rowspan, n_rows)):
            for col in range(cell.col, min(cell.col + cell.colspan, n_cols)):
                if (row, col) != (cell.row, cell.col):
                    grid[row][col] = MERGE
    return grid


def render(cells: list[Cell], n_rows: int, n_cols: int) -> str:
    """The table as lines: header rows first, a rule, then data. A merged cell shows once."""
    placed = grid(cells, n_rows, n_cols)
    header_until = _header_until(cells, n_rows)
    lines = []
    for index, row in enumerate(placed):
        cells_text = " | ".join("" if text == MERGE else text for text in row)
        if not cells_text.strip(" |"):
            continue
        lines.append(f"| {cells_text} |")
        if index == header_until - 1:
            lines.append("|" + " --- |" * n_cols)
    return "\n".join(lines)


def _header_until(cells: list[Cell], n_rows: int) -> int:
    """The header is the leading run of rows that carry header cells, so the rule goes after it."""
    cut = 0
    for row in range(n_rows):
        if any(cell.header for cell in cells if cell.row == row):
            cut = row + 1
        elif cut:
            break
    return cut


def _texts(row: list[str]) -> list[tuple[int, str]]:
    return [(col, text) for col, text in enumerate(row) if text and text != MERGE]


def _is_band(cells: list[Cell], row: int, n_cols: int) -> str:
    """A single cell spanning the width names the columns below it, it is not a data row."""
    covering = [cell for cell in cells if cell.row == row and cell.text.strip()]
    if len(covering) != 1:
        return ""
    cell = covering[0]
    return cell.text.strip() if cell.colspan >= n_cols - cell.col else ""


def rows(cells: list[Cell], n_rows: int, n_cols: int) -> list[TableRow]:
    """Every cell that a single label and a single column path point at, and nothing else."""
    placed = grid(cells, n_rows, n_cols)
    text_rows = [_texts(row) for row in placed]

    def header_paths() -> dict[int, tuple[str, ...]]:
        """Per column, the header texts above the data, top to bottom, repeats collapsed."""
        paths: dict[int, list[str]] = {col: [] for col in range(n_cols)}
        for index, row in enumerate(placed):
            if not row:
                continue
            present = [(col, text) for col, text in enumerate(row) if text and text != MERGE]
            if not present:
                continue
            if any(cell.header for cell in cells if cell.row == index):
                current = ""
                for col, text in enumerate(row):
                    if text and text != MERGE:
                        current = text
                    paths[col].append(current)
            elif _is_band(cells, index, n_cols):
                band = _is_band(cells, index, n_cols)
                for col in range(n_cols):
                    paths[col].append(band)
            else:
                break
        return {
            col: tuple(text for text in _dedupe(values) if text) for col, values in paths.items()
        }

    paths = header_paths()
    band_at = {index for index in range(n_rows) if _is_band(cells, index, n_cols)}
    out: list[TableRow] = []
    for index in range(n_rows):
        present = text_rows[index]
        if not present or index in band_at:
            continue
        if any(cell.header for cell in cells if cell.row == index):
            continue
        label_col, label = present[0]
        values = [(col, text) for col, text in present[1:] if col > label_col]
        for col, value in values:
            if len(value) > MAX_VALUE:
                continue
            path = paths.get(col) or ()
            out.append(TableRow(row=index, col=col, label=label, path=path, value=value))
    return out


def _dedupe(values: list[str]) -> list[str]:
    out: list[str] = []
    for value in values:
        if not out or out[-1] != value:
            out.append(value)
    return out


def unique_label_rows(cells: list[Cell], n_rows: int, n_cols: int) -> list[TableRow]:
    """Rows whose question appears once.

    Uniqueness is by `label + column path`, not by label: a monthly table repeats `01.01` under
    every year band, and both of those are answerable. Keying on the label alone threw away 97 % of
    the corpus's rows and would have looked like a corpus problem rather than a gate problem.
    """
    candidates = rows(cells, n_rows, n_cols)
    seen: dict[tuple[str, tuple[str, ...]], int] = {}
    for item in candidates:
        key = (item.label, item.path)
        seen[key] = seen.get(key, 0) + 1
    return [item for item in candidates if seen[(item.label, item.path)] == 1]
