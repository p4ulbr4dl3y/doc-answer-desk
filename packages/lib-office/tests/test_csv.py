"""Tests for CSV parsing, encoding detection, and delimiter sniffing."""

from __future__ import annotations

import pytest
from ocrrag_core import PermanentError, RawDoc
from ocrrag_lib_office import (
    CSV_MEDIA_TYPE,
    MAX_CSV_ROWS,
    detect_delimiter,
    extract_office_document,
    is_office_or_text,
    parse_csv,
)
from ocrrag_lib_office.fidelity import FidelityReport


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


@pytest.mark.parametrize(
    ("payload", "enc_frag"),
    [
        (b"Name,Age\nAlice,30\n", "utf-8"),
        (("Name,Age\nAlice,30\n").encode("utf-8-sig"), "utf-8"),
        ("Name,Age\nAlice,30\n".encode("utf-16-le"), "utf-16-le"),
        ("Name,Age\nAlice,30\n".encode("utf-16-be"), "utf-16-be"),
        ("a;b\n1;2\n".encode("utf-32-le"), "utf-32-le"),
        ("a;b\n1;2\n".encode("utf-32-be"), "utf-32-be"),
        ("a;b\n1;2\n".encode("utf-32"), "utf-32"),
        ("Сотрудник;Отдел\nИванов;ИТ\n".encode("cp1251"), "cp1251"),
        ("Имя;Отдел\nАнна;ИТ\nБорис;Фин\n".encode("koi8-r"), "koi8-r"),
        ("café;price\ncrème;10\n".encode("latin-1"), "latin-1"),
    ],
)
def test_csv_encoding_chain(payload: bytes, enc_frag: str) -> None:
    rep = FidelityReport()
    pages = parse_csv(payload, "chain", report=rep)
    assert enc_frag in rep.encoding
    assert pages[0].blocks[0].tables[0].n_rows >= 2


def test_csv_utf16_cyrillic_without_bom() -> None:
    rep = FidelityReport()
    pages = parse_csv("Имя;Отдел\nАнна;ИТ\n".encode("utf-16-le"), "u16", report=rep)
    assert rep.encoding == "utf-16-le"
    assert pages[0].blocks[0].tables[0].rows[0].cells[0].text == "Имя"


def test_csv_attrs_carry_encoding_and_delimiter() -> None:
    doc = extract_office_document(
        RawDoc(
            uri="up:price.csv",
            data="Артикул;Цена\nА-1;100\n".encode("cp1251"),
            media_type=CSV_MEDIA_TYPE,
        )
    )
    assert doc.attrs.get("encoding") == "cp1251"
    assert doc.attrs.get("delimiter") == ";"


def test_csv_attrs_tab_delimiter_label() -> None:
    doc = extract_office_document(
        RawDoc(uri="up:t.csv", data=b"a\tb\n1\t2\n", media_type=CSV_MEDIA_TYPE)
    )
    assert doc.attrs.get("delimiter") == "tab"


def test_csv_numeric_first_row_is_not_header() -> None:
    rep = FidelityReport()
    pages = parse_csv(b"101;250.50\n102;300.00\n", "nh", report=rep)
    assert all(not c.header for c in pages[0].blocks[0].tables[0].rows[0].cells)


def test_csv_labels_plus_values_is_header() -> None:
    rep = FidelityReport()
    pages = parse_csv(b"City;Pop\nMoscow;13M\nLondon;9M\n", "h", report=rep)
    tbl = pages[0].blocks[0].tables[0]
    assert all(c.header for c in tbl.rows[0].cells)
    assert all(not c.header for c in tbl.rows[1].cells)


def test_csv_ragged_rows_padded_with_warning() -> None:
    rep = FidelityReport()
    pages = parse_csv(b"a;b;c\n1;2\n3;4;5;6\n", "rg", report=rep)
    tbl = pages[0].blocks[0].tables[0]
    assert all(len(r.cells) == 4 for r in tbl.rows)
    assert tbl.rows[1].cells[2].text == ""
    assert "ragged_rows_padded" in rep.warnings


def test_csv_slicing_repeats_header_on_every_page() -> None:
    rep = FidelityReport()
    data = ("h1;h2\n" + "a;b\n" * 5).encode("utf-8")
    pages = parse_csv(data, "pg", report=rep, rows_per_page=2)
    assert len(pages) == 3
    for page in pages:
        head = page.blocks[0].tables[0].rows[0]
        assert [c.text for c in head.cells] == ["h1", "h2"]
        assert all(c.header for c in head.cells)
    body = [c.text for p in pages for r in p.blocks[0].tables[0].rows[1:] for c in r.cells]
    assert body == ["a", "b"] * 5


def test_csv_row_budget_exceeded() -> None:
    data = ("a;b\n" * (MAX_CSV_ROWS + 1)).encode("utf-8")
    with pytest.raises(PermanentError):
        parse_csv(data, "big")
