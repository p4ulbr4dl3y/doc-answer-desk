"""Tests for hybrid table formatting in LLM prompts."""

from __future__ import annotations

from ocrrag_core import Chunk, Hit
from ocrrag_lib_answer import format_hits, format_tables_for_prompt


def _hit(text: str, chunk_id: str = "c:1") -> Hit:
    chunk = Chunk(
        id=chunk_id,
        document_id="doc-1",
        page_from=1,
        page_to=1,
        order=0,
        text=text,
    )
    return Hit(chunk=chunk, score=1.0, score_kind="cosine")


def test_flat_table_becomes_valid_gfm_markdown():
    html = (
        "<table>"
        "<tr><th>Заголовок 1</th><th>Заголовок 2</th></tr>"
        "<tr><td>Данные 1</td><td>Данные 2</td></tr>"
        "<tr><td>Данные 3</td><td>Данные 4</td></tr>"
        "</table>"
    )
    expected = (
        "| Заголовок 1 | Заголовок 2 |\n"
        "| :--- | :--- |\n"
        "| Данные 1 | Данные 2 |\n"
        "| Данные 3 | Данные 4 |"
    )
    assert format_tables_for_prompt(html) == expected


def test_flat_table_without_th_becomes_gfm_markdown():
    html = "<table><tr><td>Регион</td><td>Код</td></tr><tr><td>Курган</td><td>45</td></tr></table>"
    expected = "| Регион | Код |\n| :--- | :--- |\n| Курган | 45 |"
    assert format_tables_for_prompt(html) == expected


def test_table_with_colspan_in_header_flattens_to_composite_columns():
    html = (
        "<table>"
        "<thead>"
        '<tr><th colspan="2">2024</th><th colspan="2">2025</th></tr>'
        "<tr><th>План</th><th>Факт</th><th>План</th><th>Факт</th></tr>"
        "</thead>"
        "<tbody>"
        "<tr><td>10</td><td>12</td><td>14</td><td>16</td></tr>"
        "<tr><td>20</td><td>22</td><td>24</td><td>26</td></tr>"
        "</tbody>"
        "</table>"
    )
    expected = (
        "| 2024 · План | 2024 · Факт | 2025 · План | 2025 · Факт |\n"
        "| :--- | :--- | :--- | :--- |\n"
        "| 10 | 12 | 14 | 16 |\n"
        "| 20 | 22 | 24 | 26 |"
    )
    assert format_tables_for_prompt(html) == expected


def test_table_with_rowspan_and_colspan_in_header_flattens_cleanly():
    html = (
        "<table>"
        "<thead>"
        "<tr>"
        '<th rowspan="2">Регион</th>'
        '<th colspan="2">2024 год</th>'
        "</tr>"
        "<tr>"
        "<th>План</th>"
        "<th>Факт</th>"
        "</tr>"
        "</thead>"
        "<tbody>"
        "<tr><td>Омск</td><td>5.0</td><td>5.4</td></tr>"
        "</tbody>"
        "</table>"
    )
    expected = (
        "| Регион | 2024 год · План | 2024 год · Факт |\n"
        "| :--- | :--- | :--- |\n"
        "| Омск | 5.0 | 5.4 |"
    )
    assert format_tables_for_prompt(html) == expected


def test_table_with_rowspan_in_data_remains_html():
    html = (
        "<table>"
        "<tr><th>Показатель</th><th>Значение</th></tr>"
        '<tr><td rowspan="2">Группа А</td><td>100</td></tr>'
        "<tr><td>200</td></tr>"
        "</table>"
    )
    assert format_tables_for_prompt(html) == html


def test_table_with_pipe_symbol_in_cell_is_escaped():
    html = (
        "<table>"
        "<tr><th>Параметр</th><th>Формула</th></tr>"
        "<tr><td>Фильтр</td><td>A | B | C</td></tr>"
        "</table>"
    )
    result = format_tables_for_prompt(html)
    assert "&#124;" in result
    assert "A &#124; B &#124; C" in result
    lines = result.splitlines()
    assert len(lines) == 3
    # Two columns in each row
    for line in lines:
        assert line.count("|") == 3  # '| col1 | col2 |' has exactly 3 pipe characters


def test_table_with_whitespace_and_linebreaks():
    html = (
        "<table>\n"
        "  <tr>\n"
        "    <th>  Показатель  </th>\n"
        "    <th>  Количество  </th>\n"
        "  </tr>\n"
        "  <tr>\n"
        "    <td>  Первая строка<br/>Вторая строка  </td>\n"
        "    <td> 100&nbsp;000 </td>\n"
        "  </tr>\n"
        "</table>"
    )
    result = format_tables_for_prompt(html)
    expected = (
        "| Показатель | Количество |\n"
        "| :--- | :--- |\n"
        "| Первая строка<br/>Вторая строка | 100 000 |"
    )
    assert result == expected


def test_invalid_html_or_broken_tags_remain_unchanged():
    broken = "<table><tr><td>unclosed cell<tr><td>broken"
    assert format_tables_for_prompt(broken) == broken

    broken_end = "<table><tr><td>no table closing tag"
    assert format_tables_for_prompt(broken_end) == broken_end


def test_divergent_row_lengths_remain_html():
    irregular = (
        "<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td><td>3</td></tr></table>"
    )
    assert format_tables_for_prompt(irregular) == irregular


def test_text_with_multiple_tables_handles_each_independently():
    flat_table = "<table><tr><th>X</th><th>Y</th></tr><tr><td>1</td><td>2</td></tr></table>"
    complex_table = (
        "<table>"
        "<tr><th>A</th><th>B</th></tr>"
        '<tr><td rowspan="2">C</td><td>D</td></tr>'
        "<tr><td>E</td></tr>"
        "</table>"
    )
    text = f"Вводный текст\n{flat_table}\nПромежуточный текст\n{complex_table}\nКонец."

    result = format_tables_for_prompt(text)
    # Flat table should be markdown
    assert "| X | Y |" in result
    assert "| 1 | 2 |" in result
    # Complex table must remain HTML
    assert complex_table in result
    # Surrounding prose intact
    assert "Вводный текст" in result
    assert "Промежуточный текст" in result
    assert "Конец." in result


def test_text_without_tables_is_untouched():
    prose = "Обычный текст без каких-либо таблиц.\nВторая строка."
    assert format_tables_for_prompt(prose) == prose


def test_format_hits_converts_table_in_chunk():
    table = "<table><tr><th>А</th><th>Б</th></tr><tr><td>1</td><td>2</td></tr></table>"
    text = f"Заголовок\n{table}"
    block = format_hits([_hit(text)], max_chars=1000)

    assert "| А | Б |" in block
    assert "| :--- | :--- |" in block
    assert "| 1 | 2 |" in block
    assert "<table>" not in block
    assert "[c:1] document=doc-1 pages=1-1" in block


def test_format_hits_respects_cut_at_boundary_with_markdown_table():
    rows = "".join(f"<tr><td>Строка {i}</td><td>Значение {i}</td></tr>" for i in range(100))
    table = f"<table><tr><th>Колонка 1</th><th>Колонка 2</th></tr>{rows}</table>"
    block = format_hits([_hit(table)], max_chars=200)

    assert "(обрезано)" in block
    assert len(block.split("\n", 1)[1]) <= 200
