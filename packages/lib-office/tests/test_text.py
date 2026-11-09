"""Tests for Markdown and TXT parsing into structured Document IR."""

from __future__ import annotations

from ocrrag_core import RawDoc
from ocrrag_lib_office import (
    MARKDOWN_MEDIA_TYPE,
    PLAIN_TEXT_MEDIA_TYPE,
    extract_office_document,
    is_office_or_text,
    parse_markdown,
    parse_txt,
)


def test_txt_parsing_paragraphs() -> None:
    text = "First paragraph.\nStill first paragraph.\n\nSecond paragraph.\n\nThird paragraph."
    pages = parse_txt(text.encode("utf-8"), "txt-1")

    assert len(pages) == 1
    page = pages[0]
    assert page.ordered is True
    assert len(page.blocks) == 3
    assert page.blocks[0].type == "text"
    assert "Still first paragraph." in page.blocks[0].text
    assert page.blocks[1].text == "Second paragraph."
    assert page.blocks[2].text == "Third paragraph."


def test_markdown_parsing_all_elements() -> None:
    md = """# Project Overview

Introduction to the project with general description.

## Key Features

- Fast digital extraction
- Office document support
- Vector search

## Data Comparison

| Engine | Speed | Accuracy |
| :--- | :---: | ---: |
| Hybrid | High | 99% |
| Paddle | Medium | 95% |

Concluding remarks and notes.
"""
    pages = parse_markdown(md.encode("utf-8"), "md-1")

    assert len(pages) == 1
    page = pages[0]
    assert page.ordered is True

    types = [b.type for b in page.blocks]
    assert types == ["title", "text", "title", "list", "title", "table", "text"]

    assert page.blocks[0].text == "Project Overview"
    assert page.blocks[2].text == "Key Features"
    assert "Fast digital extraction" in page.blocks[3].text
    assert page.blocks[4].text == "Data Comparison"

    # Table block
    table_block = page.blocks[5]
    assert len(table_block.tables) == 1
    table_data = table_block.tables[0]
    assert table_data.n_rows == 3
    assert table_data.rows[0].cells[0].header is True
    assert table_data.rows[0].cells[0].text == "Engine"
    assert table_data.rows[1].cells[0].header is False
    assert table_data.rows[1].cells[0].text == "Hybrid"
    assert table_data.rows[1].cells[2].text == "99%"


def test_markdown_extractor_facade() -> None:
    md = "# System Spec\n\nSome spec details."
    raw = RawDoc(
        uri="upload:spec.md",
        data=md.encode("utf-8"),
        media_type=MARKDOWN_MEDIA_TYPE,
    )
    assert is_office_or_text(raw.media_type) is True
    doc = extract_office_document(raw)

    assert doc.id
    assert doc.title == "System Spec"
    assert doc.heading == "System Spec"
    assert doc.media_type == MARKDOWN_MEDIA_TYPE
    assert doc.attrs.get("extractor") == "office"


def test_plain_text_extractor_facade() -> None:
    txt = "Just a simple text file.\nWith multiple lines."
    raw = RawDoc(
        uri="upload:notes.txt",
        data=txt.encode("utf-8"),
        media_type=PLAIN_TEXT_MEDIA_TYPE,
    )
    assert is_office_or_text(raw.media_type) is True
    doc = extract_office_document(raw)

    assert doc.id
    assert doc.media_type == PLAIN_TEXT_MEDIA_TYPE
    assert len(doc.pages) == 1
