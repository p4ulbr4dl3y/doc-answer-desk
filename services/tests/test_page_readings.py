"""How a page was read reaches a reader; the rest of the engine's diagnostics do not."""

from ocrrag_core import Block, Document, Page
from ocrrag_services.page_views import PageReading, page_readings
from ocrrag_services.policy import is_provenance_attr


def _document(pages: int, attrs: dict[str, str]) -> Document:
    return Document(
        id="d",
        source="d.pdf",
        content_hash="h",
        pages=tuple(
            Page(index=index, width=10, height=10, blocks=(Block(id=f"b{index}", text="текст"),))
            for index in range(pages)
        ),
        attrs=attrs,
    )


def test_every_page_gets_the_path_it_was_read_by_and_the_reasons() -> None:
    document = _document(
        3,
        {
            "hybrid.page.0.route": "digital",
            "hybrid.page.1.route": "fast",
            "hybrid.page.2.route": "vlm",
            "hybrid.page.2.reasons": "complex_layout,low_confidence",
        },
    )

    assert page_readings(document) == (
        PageReading(index=0, route="digital"),
        PageReading(index=1, route="fast"),
        PageReading(index=2, route="vlm", reasons=("complex_layout", "low_confidence")),
    )


def test_a_single_image_keeps_its_reading_at_the_document_level() -> None:
    document = _document(1, {"hybrid.route": "vlm", "hybrid.reasons": "requested"})

    assert page_readings(document) == (PageReading(index=0, route="vlm", reasons=("requested",)),)


def test_a_page_the_engine_said_nothing_about_is_not_invented() -> None:
    assert page_readings(_document(2, {"ocr": "paddle"})) == ()
    assert page_readings(_document(2, {"hybrid.page.0.route": "telepathy"})) == ()


def test_per_page_diagnostics_are_provenance_not_reader_tags() -> None:
    assert is_provenance_attr("hybrid.page.167.preprocess.validation")
    assert is_provenance_attr("ocr.confidence.page.3.p10")
    assert is_provenance_attr("dpi")
    assert not is_provenance_attr("department")
    assert not is_provenance_attr("hybrid")


def test_a_report_counts_the_pages_by_path_from_the_attrs_alone() -> None:
    from ocrrag_services.page_views import ReadingCounts, reading_counts

    paged = {
        "hybrid.page.0.route": "digital",
        "hybrid.page.1.route": "fast",
        "hybrid.page.10.route": "fast",
        "hybrid.page.2.route": "vlm",
        "hybrid.page.2.reasons": "complex_layout",
        "hybrid.route": "fast",
    }

    # The per-page keys are the document; a stray document-level key does not add a page.
    assert reading_counts(paged) == ReadingCounts(digital=1, fast=2, vlm=1)
    assert reading_counts({"hybrid.route": "vlm"}) == ReadingCounts(vlm=1)
    assert reading_counts({"ocr": "paddle"}) == ReadingCounts()
