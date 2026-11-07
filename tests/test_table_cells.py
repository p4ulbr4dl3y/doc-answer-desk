"""A table question is built from a cell, so the answer is the cell and the gate is arithmetic.

The corpus stores tables twice: flattened HTML inside chunk text (where a number has lost its
column) and a cell grid with `rowspan`/`colspan`. These tests pin the second reading, because every
mistake here becomes a training row that teaches a number belonging to no column.
"""

from __future__ import annotations

import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

from table_cells import MERGE, Cell, render, rows, unique_label_rows  # noqa: E402


def month_table() -> list[Cell]:
    """2024 год spans nothing in the grid, it is a band row: months sit under it."""
    return [
        Cell(row=0, col=0, header=True, text="Регион"),
        Cell(row=0, col=1, colspan=2, header=True, text="2025 г."),
        Cell(row=1, col=90 - 90, header=True, text=""),  # a blank corner cell, as the OCR gives it
        Cell(row=1, col=1, header=True, text="Январь"),
        Cell(row=1, col=2, header=True, text="Февраль"),
        Cell(row=2, col=0, colspan=3, text="2024 год"),
        Cell(row=3, col=0, text="Курганская область"),
        Cell(row=3, col=1, text="3,9"),
        Cell(row=3, col=2, text="4,1"),
        Cell(row=4, col=0, text="Омская область"),
        Cell(row=4, col=1, text="5,0"),
        Cell(row=4, col=2, text="5,4"),
    ]


def test_a_value_is_answered_by_its_label_and_its_column() -> None:
    found = {(item.label, item.value): item.path for item in rows(month_table(), 5, 3)}
    assert found[("Курганская область", "4,1")] == ("2025 г.", "Февраль", "2024 год")
    assert found[("Омская область", "5,4")] == ("2025 г.", "Февраль", "2024 год")


def test_a_column_under_a_spanning_header_inherits_it() -> None:
    """`2025 г.` spans both months: without the span, February has no year and the row is unusable."""
    february = [item for item in rows(month_table(), 5, 3) if item.value == "4,1"][0]
    assert february.path[0] == "2025 г."


def test_a_band_row_names_the_columns_below_it_and_is_not_data() -> None:
    found = rows(month_table(), 5, 3)
    assert not any(item.label == "2024 год" for item in found)
    assert all("2024 год" in item.path for item in found if item.row >= 3)


def test_a_label_used_twice_is_dropped() -> None:
    cells = [
        Cell(row=0, col=0, header=True, text="Регион"),
        Cell(row=0, col=1, header=True, text="Март"),
        Cell(row=1, col=0, text="Омская область"),
        Cell(row=1, col=1, text="5,4"),
        Cell(row=2, col=0, text="Омская область"),
        Cell(row=2, col=1, text="6,1"),
    ]
    assert len(rows(cells, 3, 2)) == 2
    assert unique_label_rows(cells, 3, 2) == []


def test_a_question_never_asks_about_a_cell_of_nothing() -> None:
    cells = [
        Cell(row=0, col=0, header=True, text="Регион"),
        Cell(row=0, col=1, header=True, text="Итог"),
        Cell(row=1, col=0, text="Тверская область"),
        Cell(row=1, col=1, text=""),
        Cell(row=1, col=2, text="4,1"),
    ]
    found = rows(cells, 2, 3)
    assert [(item.label, item.value) for item in found] == [("Тверская область", "4,1")]


def test_the_rendered_table_keeps_the_header_and_the_merge() -> None:
    text = render(month_table(), 5, 3)
    assert text.splitlines()[0] == "| Регион | 2025 г. |  |"
    assert "Курганская область | 3,9 | 4,1" in text
    assert MERGE not in text


def test_a_wide_band_is_not_read_as_a_row_of_values() -> None:
    cells = [
        Cell(row=0, col=0, header=True, text="Показатель"),
        Cell(row=0, col=1, header=True, text="Значение"),
        Cell(row=1, col=0, colspan=2, text="Иностранная валюта"),
        Cell(row=2, col=0, text="01.01"),
        Cell(row=2, col=1, text="6 219"),
    ]
    found = rows(cells, 3, 2)
    assert [(item.label, item.value, item.path) for item in found] == [
        ("01.01", "6 219", ("Значение", "Иностранная валюта"))
    ]
