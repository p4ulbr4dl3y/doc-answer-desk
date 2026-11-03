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

import hashlib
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


def page_fingerprint(page: Page) -> str:
    """What the machine read on this page, as one short id.

    A version is anchored to `document_id` + `page_index`, and a page index is not an
    identity: re-recognition may return a different number of pages, and then index 7 of the
    new document is not the page a person corrected. The fingerprint is how a version says
    «I was written over *this* reading» instead of «over whatever is at index 7 now».
    """
    digest = hashlib.sha256()
    for block in page.blocks:
        digest.update(block.type.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(block.text.strip().encode("utf-8"))
        digest.update(b"\x00")
        digest.update(repr(block.bbox).encode("utf-8"))
        digest.update(b"\x01")
    return digest.hexdigest()[:16]


def stale_pages(
    document: Document, versions: list[PageVersion] | tuple[PageVersion, ...]
) -> frozenset[int]:
    """Corrected pages whose machine reading is no longer the one they were written over.

    Empty machine hash means the version predates fingerprinting: trust it, because refusing
    it would throw away a person's work over a field that did not exist.
    """
    replacements = versions_by_page(list(versions))
    return frozenset(
        page.index
        for page in document.pages
        if (replacement := replacements.get(page.index))
        and replacement.machine_hash
        and replacement.machine_hash != page_fingerprint(page)
    )


def keep_corrected_pages(
    fresh: Document,
    previous: Document,
    versions: list[PageVersion] | tuple[PageVersion, ...],
) -> tuple[Document, tuple[int, ...]]:
    """`fresh` with the previous machine page kept wherever a person took the page over.

    A re-read exists to replace what the machine said. A page a human corrected is not the
    machine's to replace (clause 4), and there is no way to ask an engine for "every page but
    these": the reading is whole-document. So the fresh reading is used for the pages that are
    still the machine's, and the store keeps the old machine page for the rest.

    Keeping it is also what keeps the correction *valid*: `PageVersion.machine_hash` was
    written over the machine's page, so replacing that page would make every human version
    stale and silently drop a person's work out of the index. The returned indexes are the
    pages that were left alone, so the caller can say how many.

    Only possible when both readings have the same number of pages: otherwise an index is not
    a page, and the ordinary staleness rule has to speak instead of a guess.
    """
    corrected = corrected_pages(versions) & {page.index for page in previous.pages}
    if not corrected or len(fresh.pages) != len(previous.pages):
        return fresh, ()
    kept = {page.index: page for page in previous.pages if page.index in corrected}
    pages = tuple(kept.get(page.index, page) for page in fresh.pages)
    return fresh.model_copy(update={"pages": pages}), tuple(sorted(corrected))


def apply_page_versions(
    document: Document, versions: list[PageVersion] | tuple[PageVersion, ...]
) -> Document:
    """`document` with every corrected page replaced, everything else untouched.

    `Document.pages` may be empty (some resources carry only `page_count`), in which case
    there is nothing to replace and nothing to invent: the caller gets its document back.
    Geometry travels with the version, because a person may have re-cropped the page.

    A version whose machine reading has changed is not applied: attaching it would put one
    page's text on another page, which is worse than the correction being out of date.
    `stale_pages` says which ones, so the caller can count them out loud.
    """
    replacements = versions_by_page(list(versions))
    if not replacements or not document.pages:
        return document
    stale = stale_pages(document, versions)
    pages = tuple(
        # The human's order is the order: the chunker sorts the machine's blocks by
        # geometry, and doing that to a page somebody just reordered would undo the edit.
        replacement.page.model_copy(update={"ordered": True})
        if (replacement := replacements.get(page.index)) and page.index not in stale
        else page
        for page in document.pages
    )
    return document.model_copy(update={"pages": pages})


__all__ = [
    "PageProvenance",
    "PageVersion",
    "apply_page_versions",
    "corrected_pages",
    "keep_corrected_pages",
    "page_fingerprint",
    "stale_pages",
    "versions_by_page",
]
