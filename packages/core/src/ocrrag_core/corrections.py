"""Page versions: the one place a human overrides what the machine read (ADR-0044).

The correction lives on the *interpretation* layer — the blocks of one page — never on the
production layer. A chunk is `f(page, chunker config)`, so the only way to make a corrected
page searchable is to correct the page and let the chunker run again. `PageVersion` is
therefore a whole page, not a diff: re-recognition renumbers block ids, and a patch anchored
to them would silently attach itself to the wrong block.

`apply_page_versions` is a pure function on purpose. Ingest, saving an edit and
re-recognition all go through it: three paths that each interpreted "a corrected page" on
their own would disagree within a month.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from .types import Document, Page, Spec

# Who produced the blocks of this page. `ocr-region` is a re-read of one area of a scan
# (a figure, a broken table) pasted back into the page; `human` means a person typed it.
PageProvenance = Literal["ocr", "human", "ocr-region"]


class PageVersion(Spec):
    """A page as a human left it, with the revision it replaced.

    `machine_hash` is the id of the machine page this version was written over. It is what
    makes "return to the machine variant" provable — the call only needs to delete the
    version — and what lets a re-recognition say «this page was already corrected» instead
    of quietly overwriting it. Empty means the version predates the field, not "no machine
    page": a version always has one.
    """

    document_id: str
    page: Page
    revision: int = 1
    author: str = ""
    at: datetime = datetime(1970, 1, 1, tzinfo=UTC)
    provenance: PageProvenance = "human"
    machine_hash: str = ""

    @property
    def page_index(self) -> int:
        return self.page.index


def versions_by_page(
    versions: tuple[PageVersion, ...] | list[PageVersion],
) -> dict[int, PageVersion]:
    """One version per page: the newest revision wins, and a repeat is not an error.

    A version store appends, so two versions of the same page can be present at once.
    Refusing here would make reading history order-dependent; taking the highest revision
    is what the caller means by "the page as it stands".
    """
    newest: dict[int, PageVersion] = {}
    for version in versions:
        current = newest.get(version.page_index)
        if current is None or version.revision > current.revision:
            newest[version.page_index] = version
    return newest


def corrected_pages(versions: tuple[PageVersion, ...] | list[PageVersion]) -> frozenset[int]:
    """The page indexes a human took over: what a re-recognition must not touch (clause 4)."""
    return frozenset(versions_by_page(versions))


def apply_page_versions(
    document: Document, versions: list[PageVersion] | tuple[PageVersion, ...]
) -> Document:
    """`document` with every corrected page replaced, everything else untouched.

    `Document.pages` may be empty (some resources carry only `page_count`), in which case
    there is nothing to replace and nothing to invent: the caller gets its document back.
    Geometry travels with the version, because a person may have re-cropped the page.
    """
    replacements = versions_by_page(list(versions))
    if not replacements or not document.pages:
        return document
    pages = tuple(
        replacement.page if (replacement := replacements.get(page.index)) else page
        for page in document.pages
    )
    return document.model_copy(update={"pages": pages})


__all__ = [
    "PageProvenance",
    "PageVersion",
    "apply_page_versions",
    "corrected_pages",
    "versions_by_page",
]
