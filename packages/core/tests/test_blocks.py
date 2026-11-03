"""A running line that holds nothing but a number is the page's number (ADR-0054)."""

from ocrrag_core.blocks import refine_type, refine_types
from ocrrag_core.types import Block, Document, Page


def block(kind: str, text: str, block_id: str = "b1") -> Block:
    return Block(id=block_id, type=kind, text=text)  # type: ignore[arg-type]


def document(*blocks: Block) -> Document:
    page = Page(index=0, width=600, height=800, blocks=blocks)
    return Document(id="doc-1", source="file.pdf", content_hash="abc", pages=(page,))


def test_a_number_in_the_header_is_the_page_number() -> None:
    assert refine_type("header", "51") == "page_number"


def test_a_number_in_the_footer_is_the_page_number_too() -> None:
    # The running line at the bottom is as much a running line as the one at the top.
    assert refine_type("footer", "7") == "page_number"


def test_surrounding_whitespace_does_not_hide_the_number() -> None:
    assert refine_type("header", "  12\n") == "page_number"


def test_a_real_running_head_stays_a_header() -> None:
    assert refine_type("header", "Приказ № 912") == "header"
    # A footer that carries an address is furniture, not an address of a page.
    assert refine_type("footer", "www.mnr.gov.ru") == "footer"


def test_a_quantity_is_not_a_page_number() -> None:
    # Five digits is not a page anything has, and «12000» is a value in the document.
    assert refine_type("header", "12000") == "header"


def test_a_roman_folio_is_left_alone_with_its_label() -> None:
    # No rule here reads roman numerals: guessing which of them is a page would be a new
    # invention, and the corpus this rule was written for counts in arabic digits.
    assert refine_type("header", "XIV") == "header"


def test_only_a_running_line_can_be_a_page_number() -> None:
    # A paragraph that happens to be a number is a value in the document, and a heading
    # that is a year is a heading.
    assert refine_type("text", "12") == "text"
    assert refine_type("title", "2024") == "title"
    assert refine_type("page_number", "12") == "page_number"


def test_a_document_with_nothing_to_refine_is_returned_as_it_is() -> None:
    doc = document(block("text", "Статья 128"), block("header", "Приказ № 912", "b2"))
    assert refine_types(doc) is doc


def test_the_document_keeps_its_pages_and_the_blocks_it_did_not_touch() -> None:
    text = block("text", "Статья 128")
    header = block("header", "51", "b2")
    doc = document(text, header)

    refined = refine_types(doc)

    assert refined.pages[0].blocks[0] is text
    assert refined.pages[0].blocks[1].type == "page_number"
    assert refined.pages[0].blocks[1].text == "51"
    assert refined.pages[0].blocks[1].id == "b2"
