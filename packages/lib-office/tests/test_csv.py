"""Tests for CSV parsing, encoding detection, and delimiter sniffing."""

from __future__ import annotations

from ocrrag_core import RawDoc
from ocrrag_lib_office import (
    CSV_MEDIA_TYPE,
    detect_delimiter,
    extract_office_document,
    is_office_or_text,
    parse_csv,
)


def test_csv_utf8_comma() -> None:
    content = "Name,Age,Role\nAlice,30,Engineer\nBob,25,Designer\n"
    data = content.encode("utf-8")
    pages = parse_csv(data, "csv-1")

    assert len(pages) == 1
    page = pages[0]
    assert len(page.blocks) == 1
    block = page.blocks[0]
    assert block.type == "table"
    table = block.tables[0]
    assert table.n_rows == 3
    assert table.rows[0].cells[0].header is True
    assert table.rows[0].cells[0].text == "Name"
    assert table.rows[1].cells[2].text == "Engineer"


def test_csv_cp1251_semicolon() -> None:
    content = "Сотрудник;Отдел;Оклад\nИванов;ИТ;150000\nПетров;Бухгалтерия;120000\n"
    data = content.encode("cp1251")
    pages = parse_csv(data, "csv-2")

    assert len(pages) == 1
    table = pages[0].blocks[0].tables[0]
    assert table.n_rows == 3
    assert table.rows[0].cells[0].text == "Сотрудник"
    assert table.rows[1].cells[1].text == "ИТ"


def test_csv_utf8_bom() -> None:
    content = "\ufeffProduct\tPrice\nApple\t1.5\nBanana\t0.8\n"
    data = content.encode("utf-8")
    pages = parse_csv(data, "csv-3")

    assert len(pages) == 1
    table = pages[0].blocks[0].tables[0]
    assert table.n_rows == 3
    assert table.rows[0].cells[0].text == "Product"
    assert table.rows[1].cells[1].text == "1.5"


def test_delimiter_sniffer() -> None:
    assert detect_delimiter("a,b,c\n1,2,3") == ","
    assert detect_delimiter("a;b;c\n1;2;3") == ";"
    assert detect_delimiter("a\tb\tc\n1\t2\t3") == "\t"
    assert detect_delimiter("a|b|c\n1|2|3") == "|"


def test_csv_extractor_facade() -> None:
    data = b"City,Pop\nMoscow,13M\nLondon,9M\n"
    raw = RawDoc(
        uri="upload:cities.csv",
        data=data,
        media_type=CSV_MEDIA_TYPE,
    )
    assert is_office_or_text(raw.media_type) is True
    doc = extract_office_document(raw)

    assert doc.id
    assert doc.media_type == CSV_MEDIA_TYPE
    assert len(doc.pages) == 1
    assert doc.attrs.get("extractor") == "office"
