"""The OCR hands back HTML tables and the corpus keeps them verbatim: this step is the difference
between a fragment a model can read and 567 `<td>` tags in the same window.
"""

from __future__ import annotations

import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

from table_text import normalize_tables  # noqa: E402


def test_a_row_becomes_one_line() -> None:
    html = "<table><tr><td>Курганская область</td><td>3,9</td><td>4,2</td></tr></table>"
    assert normalize_tables(html) == "Курганская область | 3,9 | 4,2"


def test_a_chunk_that_starts_inside_a_table_still_splits() -> None:
    """The chunker cuts tables anywhere: `<tr>` without an opening `<table>` is the normal case."""
    html = "<tr><td>Омская область</td><td>5,4</td></tr><tr><td>Тверская</td><td>4,1</td></tr>"
    assert normalize_tables(html).splitlines() == [
        "Омская область | 5,4",
        "Тверская | 4,1",
    ]


def test_prose_without_a_table_is_untouched() -> None:
    prose = "Информационный бюллетень\nСтатистические показатели\nМосква\n2025"
    assert normalize_tables(prose) == prose


def test_an_empty_cell_does_not_become_a_dangling_separator() -> None:
    html = "<tr><td></td><td>2024 г.</td><td></td><td>2025 г.</td></tr>"
    assert normalize_tables(html) == "2024 г. | 2025 г."


def test_a_row_of_nothing_is_not_a_line() -> None:
    html = '<tr><td colspan="2"></td><td></td></tr><tr><td>Май</td><td>4,8</td></tr>'
    assert normalize_tables(html) == "Май | 4,8"


def test_entities_are_decoded_and_breaks_do_not_split_a_cell() -> None:
    html = "<tr><td>А&amp;Б<br>итого</td><td>1&nbsp;234</td></tr>"
    assert normalize_tables(html) == "А&Б итого | 1 234"


def test_tag_attributes_do_not_leak_into_the_text() -> None:
    html = '<tr><td rowspan="2" colspan=2">Яблоки</td><td>1</td></tr>'
    assert normalize_tables(html) == "Яблоки | 1"
