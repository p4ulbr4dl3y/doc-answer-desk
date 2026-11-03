"""Page versions: the correction replaces a page and nothing else (ADR-0044)."""

from __future__ import annotations

from ocrrag_core.corrections import (
    PageVersion,
    apply_page_versions,
    corrected_pages,
    keep_corrected_pages,
    page_fingerprint,
    stale_pages,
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


def test_a_correction_lands_only_on_the_reading_it_was_written_over() -> None:
    document = _doc(_page(0, "машинный"), _page(1, "второй"))
    version = _version(0, "исправленный").model_copy(
        update={"machine_hash": page_fingerprint(_page(0, "машинный"))}
    )

    applied = apply_page_versions(document, [version])

    assert [block.text for block in applied.pages[0].blocks] == ["исправленный"]
    assert stale_pages(document, [version]) == frozenset()


def test_a_page_re_read_into_something_else_keeps_the_machine_text() -> None:
    document = _doc(_page(0, "совсем другой текст"))
    stale = _version(0, "исправленный").model_copy(
        update={"machine_hash": page_fingerprint(_page(0, "машинный"))}
    )

    applied = apply_page_versions(document, [stale])

    # Index 0 is not an identity: putting the correction here would print one page's text
    # over another's, so the machine reading stays and the caller can count the skip.
    assert [block.text for block in applied.pages[0].blocks] == ["совсем другой текст"]
    assert stale_pages(document, [stale]) == frozenset({0})


def test_a_version_without_a_fingerprint_is_trusted() -> None:
    document = _doc(_page(0, "машинный"))

    applied = apply_page_versions(document, [_version(0, "исправленный")])

    assert [block.text for block in applied.pages[0].blocks] == ["исправленный"]


def test_the_fingerprint_ignores_the_block_ids_but_not_the_text() -> None:
    left = Page(index=0, blocks=(Block(id="1:a", text="строка"),))
    same = Page(index=0, blocks=(Block(id="9:z", text=" строка "),))
    other = Page(index=0, blocks=(Block(id="1:a", text="другая строка"),))

    assert page_fingerprint(left) == page_fingerprint(same)
    assert page_fingerprint(left) != page_fingerprint(other)


def test_a_corrected_page_is_read_in_the_order_the_person_left_it() -> None:
    document = _doc(_page(0, "третья", "первая"))

    applied = apply_page_versions(document, [_version(0, "первая", "третья")])

    # The chunker sorts the machine's blocks by geometry; doing that to a page somebody just
    # reordered would silently undo the whole point of the correction.
    assert applied.pages[0].ordered is True
    assert document.pages[0].ordered is False


def test_a_re_read_keeps_the_page_a_person_corrected() -> None:
    previous = _doc(_page(0, "машинный"), _page(1, "второй прочитанный"))
    fresh = _doc(_page(0, "новое чтение"), _page(1, "новое чтение второго"))
    version = _version(0, "исправленный").model_copy(
        update={"machine_hash": page_fingerprint(_page(0, "машинный"))}
    )

    kept, indexes = keep_corrected_pages(fresh, previous, [version])

    # The machine may only replace what is still the machine's. Index 0 was not re-read at
    # all: it keeps the page the correction was written over.
    assert [block.text for block in kept.pages[0].blocks] == ["машинный"]
    assert [block.text for block in kept.pages[1].blocks] == ["новое чтение второго"]
    assert indexes == (0,)
    # And because that page did not move, the correction still lands on it.
    applied = apply_page_versions(kept, [version])
    assert [block.text for block in applied.pages[0].blocks] == ["исправленный"]
    assert stale_pages(kept, [version]) == frozenset()


def test_a_re_read_that_changed_the_page_count_keeps_nothing() -> None:
    previous = _doc(_page(0, "машинный"), _page(1, "второй"))
    fresh = _doc(_page(0, "новое чтение"))

    kept, indexes = keep_corrected_pages(fresh, previous, [_version(0, "исправленный")])

    # An index is not a page: when the reading has a different shape, substituting by number
    # would paste one page's machine text under another page's correction.
    assert kept is fresh
    assert indexes == ()


def test_a_re_read_of_an_uncorrected_document_keeps_nothing() -> None:
    previous = _doc(_page(0, "машинный"))
    fresh = _doc(_page(0, "новое чтение"))

    kept, indexes = keep_corrected_pages(fresh, previous, [])

    assert kept is fresh
    assert indexes == ()
