"""Tests for Markdown and TXT parsing into structured Document IR."""

from __future__ import annotations

from ocrrag_core import RawDoc
from ocrrag_lib_office import (
    MARKDOWN_MEDIA_TYPE,
    PLAIN_TEXT_MEDIA_TYPE,
    FidelityReport,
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


def test_markdown_commonmark_ast_not_line_regex() -> None:
    md = (
        "# Real Title\n\n"
        "```python\n# \u043d\u0435 \u0437\u0430\u0433\u043e\u043b\u043e\u0432\u043e\u043a\n"
        "---\nprint(1)\n```\n"
    )
    rep = FidelityReport()
    pages = parse_markdown(md.encode("utf-8"), "md-ast", report=rep)

    titles = [b.text for b in pages[0].blocks if b.type == "title"]
    assert titles == ["Real Title"]
    fenced = [b for b in pages[0].blocks if b.type == "text" and "print(1)" in b.text]
    assert len(fenced) == 1
    assert fenced[0].text.startswith("```python")
    assert rep.code_blocks == 1


def test_markdown_fenced_code_and_yaml_frontmatter() -> None:
    md = (
        "---\ntitle: \u0420\u0443\u043a\u043e\u0432\u043e\u0434\u0441\u0442\u0432\u043e\n"
        "tag: ops\n---\n\n"
        "# \u0412\u0432\u0435\u0434\u0435\u043d\u0438\u0435\n\n"
        "```bash\nuv run ocrrag ask\n```\n"
    )
    doc = extract_office_document(
        RawDoc(uri="guide.md", data=md.encode(), media_type="text/markdown")
    )
    assert doc.title == "\u0420\u0443\u043a\u043e\u0432\u043e\u0434\u0441\u0442\u0432\u043e"
    assert doc.attrs.get("frontmatter_keys") == "title,tag"
    assert doc.attrs.get("code_blocks") == "1"
    joined = "\n".join(b.text for b in doc.pages[0].blocks)
    assert "```bash\nuv run ocrrag ask\n```" in joined
    assert "---" not in joined
    rep2 = FidelityReport()
    parse_markdown(md.encode(), "md-fm", report=rep2)
    assert rep2.code_blocks == 1
    assert rep2.frontmatter_keys == ["title", "tag"]


def test_markdown_frontmatter_lookalike_not_dropped() -> None:
    md = "---\n\nSome intro text here.\n\n---\n\nReal body.\n"
    pages = parse_markdown(md.encode("utf-8"), "md-hr")
    joined = "\n".join(b.text for b in pages[0].blocks)
    assert "Some intro text here." in joined
    assert "Real body." in joined


def test_markdown_nested_lists_tables_links_html() -> None:
    md = (
        "# T\n\n"
        "- a\n  - b\n    - c\n  - d\n\n"
        "1. one\n2. two\n\n"
        "Name | Age\n--- | ---\nAnn | 3\n\n"
        "| X | Y |\n| --- | --- |\n| 1 | 2 |\n\n"
        "See [portal](https://intranet.local/docs).\n\n"
        "<div>html block</div>\n"
    )
    rep = FidelityReport()
    pages = parse_markdown(md.encode("utf-8"), "md-mix", report=rep)
    blocks = pages[0].blocks

    lists = [b.text for b in blocks if b.type == "list"]
    assert len(lists) == 2
    assert "- a" in lists[0]
    assert "  - b" in lists[0]
    assert "    - c" in lists[0]
    assert "1. one" in lists[1]
    assert "2. two" in lists[1]

    tables = [b for b in blocks if b.type == "table"]
    assert len(tables) == 2
    assert tables[0].tables[0].rows[0].cells[0].text == "Name"
    assert tables[0].tables[0].rows[1].cells[1].text == "3"
    assert tables[1].tables[0].rows[0].cells[0].header is True

    joined = "\n".join(b.text for b in blocks)
    assert "portal (https://intranet.local/docs)" in joined
    assert rep.dropped_html >= 1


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
