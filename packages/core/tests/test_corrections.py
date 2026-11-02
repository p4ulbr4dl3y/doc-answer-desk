"""Page versions: the correction replaces a page and nothing else (ADR-0044)."""

from __future__ import annotations

from ocrrag_core.corrections import (
    PageVersion,
    apply_page_versions,
    corrected_pages,
    versions_by_page,
)
from ocrrag_core.types import Block, Document, Page


def _page(index: int, *texts: str) -> Page:
    return Page(
        index=index,
        width=1654,
        height=2339,
        blocks=tuple(Block(id=f"{index}:{i}", text=text) for i, text in enumerate(texts)),
    )


def _doc(*pages: Page) -> Document:
    return Document(id="doc-1", source="s3://scan.pdf", content_hash="h", pages=pages)


def _version(index: int, *texts: str, revision: int = 1) -> PageVersion:
    return PageVersion(document_id="doc-1", page=_page(index, *texts), revision=revision)


def test_a_corrected_page_replaces_the_machine_page_and_only_it() -> None:
    document = _doc(_page(0, "машинный"), _page(1, "нетронутый"))

    result = apply_page_versions(document, [_version(0, "исправленный")])

    assert [block.text for block in result.pages[0].blocks] == ["исправленный"]
    assert [block.text for block in result.pages[1].blocks] == ["нетронутый"]
    assert result.pages[1] is document.pages[1], "an uncorrected page must not be rebuilt"


def test_the_newest_revision_wins_and_history_order_does_not_matter() -> None:
    older = _version(0, "первая правка", revision=3)
    newer = _version(0, "вторая правка", revision=4)

    assert versions_by_page([older, newer])[0].revision == 4
    assert versions_by_page([newer, older])[0].revision == 4
    assert apply_page_versions(_doc(_page(0, "машинный")), [newer, older]).pages[0].blocks[
        0
    ].text == ("вторая правка")


def test_a_version_for_a_page_the_document_does_not_have_is_not_invented() -> None:
    """A stale version outliving its page is not a fault: the page list decides."""
    document = _doc(_page(0, "машинный"))

    result = apply_page_versions(document, [_version(7, "фантом")])

    assert [page.index for page in result.pages] == [0]
    assert result.pages[0].blocks[0].text == "машинный"


def test_an_empty_version_list_returns_the_same_document() -> None:
    document = _doc(_page(0, "машинный"))

    assert apply_page_versions(document, []) == document


def test_a_document_without_pages_is_returned_as_is() -> None:
    """Some resources carry only `page_count`; correcting them has nothing to replace."""
    document = Document(id="doc-1", source="s3://scan.pdf", content_hash="h")

    assert apply_page_versions(document, [_version(0, "исправленный")]) == document


def test_corrected_pages_is_what_re_recognition_must_skip() -> None:
    versions = [_version(0, "a"), _version(5, "b", revision=2)]

    assert corrected_pages(versions) == frozenset({0, 5})


def test_a_version_keeps_the_geometry_a_person_re_cropped() -> None:
    document = _doc(_page(0, "машинный"))
    cropped = PageVersion(
        document_id="doc-1",
        page=Page(index=0, width=900, height=1200, blocks=(Block(id="x", text="обрезано"),)),
    )

    result = apply_page_versions(document, [cropped])

    assert (result.pages[0].width, result.pages[0].height) == (900, 1200)
