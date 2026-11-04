"""Structural conformance for the storage protocols that live in the libs.

`BlobStorage` and `PageCacheStore` (`lib-storage`), `LayoutStore` (`lib-layout`) and
`DocumentCache` (`plugin-ocr-unlimited`) are protocols with more than one implementation,
but they are not ports: ADR-0057 keeps them in the libs because a plugin never composes
them and a new backend is a constructor argument, not an entry point. They still owe their
callers the behaviour their docstrings promise, so these checks take a duck-typed `object`
and assert that behaviour. There is no `PORTS` entry, no protocol version and no import of
a lib: adding a check here is not a contract bump.

They share one module on purpose: `conformance/<port>.py` is reserved for a registered
port by ARCH011, and none of these is one.
"""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable
from typing import Any, cast

from ..corrections import PageVersion
from ..errors import PermanentError
from ..types import Block, Document, Page


def _async_method(target: object, name: str) -> Callable[..., Awaitable[Any]]:
    """The async method `name` of a duck-typed storage object."""
    method = getattr(target, name, None)
    assert callable(method), f"{target!r} does not implement {name}()"
    return cast("Callable[..., Awaitable[Any]]", method)


def _sync_method(target: object, name: str) -> Callable[..., Any]:
    """The sync method `name` of a duck-typed storage object."""
    method = getattr(target, name, None)
    assert callable(method), f"{target!r} does not implement {name}()"
    return cast("Callable[..., Any]", method)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _refused(call: Callable[[], object]) -> bool:
    """Whether `call` refused the write, whatever exception type the adapter uses.

    The lib owns its error classes and core must not import them, so the check asks only
    that the write did not silently succeed; the state assertions after it prove that a
    refusal also left the stored data alone.
    """
    try:
        call()
    except Exception:
        # The lib owns its error classes and core must not import them: any refusal is
        # enough here, and the state assertions after it prove nothing was written.
        return True
    return False


def _page(index: int, text: str) -> Page:
    return Page(
        index=index,
        width=100,
        height=100,
        blocks=(Block(id=f"conformance-p{index}-b0", type="text", text=text),),
    )


def _document(content_hash: str, source: str) -> Document:
    return Document(
        id=content_hash[:16],
        source=source,
        content_hash=content_hash,
        pages=(
            Page(
                index=0,
                width=1,
                height=1,
                blocks=(Block(id="conformance-p0-b0", type="text", text="conformance"),),
            ),
        ),
        attrs={"ocr": "conformance", "mode": "base"},
    )


async def check_blob_store(store: object) -> None:
    """`BlobStorage`: content-addressed bytes, idempotent writes and deletes.

    Catches a store that rewrites an existing address (the first upload disappears), that
    returns something other than the SHA-256 of the bytes, and a delete that is not
    idempotent or that reports a removal it did not perform.
    """
    read = _async_method(store, "read")
    put = _async_method(store, "put")
    delete = _async_method(store, "delete")

    first = b"%PDF-1.7 conformance blob one"
    second = b"%PDF-1.7 conformance blob two"

    digest = await put(first)
    assert isinstance(digest, str), "put must return a digest as a str"
    assert digest, "put must return a non-empty digest"
    assert digest == _sha256(first), "the address must be the SHA-256 of the bytes"
    assert await read(digest) == first, "read must return the exact bytes put stored"

    assert await put(first) == digest, "the same bytes must keep one address"
    assert await read(digest) == first, "a repeated put must not lose the bytes"

    other = await put(second)
    assert other != digest, "different bytes must have a different address"
    assert await read(digest) == first, "a second put must not overwrite the first blob"
    assert await read(other) == second

    assert await delete(digest) is True, "delete must report the blob it removed"
    assert await delete(digest) is False, "a repeated delete must be a no-op"
    gone = False
    try:
        await read(digest)
    except PermanentError:
        gone = True
    assert gone, "a deleted blob must not be readable"
    assert await read(other) == second, "deleting one blob must not touch another"


async def check_page_cache(cache: object) -> None:
    """`PageCacheStore`: a miss is None, the key is (hash, index, side), deletes are scoped.

    Catches a redraw that keeps the stale raster (data loss on overwrite), a key that
    ignores the page index or the long side, a delete that returns None instead of a
    count, a delete that is not idempotent and a delete that scrubs another document.
    """
    get = _async_method(cache, "get")
    put = _async_method(cache, "put")
    delete_document = _async_method(cache, "delete_document")

    first = _sha256(b"page cache document one")
    second = _sha256(b"page cache document two")

    assert await get(first, 0, 800) is None, "a miss must be None, not an error"

    await put(first, 0, 800, b"page-0-800")
    assert await get(first, 0, 800) == b"page-0-800", "the cache did not round-trip a page"

    await put(first, 0, 1600, b"page-0-1600")
    assert await get(first, 0, 800) == b"page-0-800", "the long side is part of the key"
    await put(first, 1, 800, b"page-1-800")
    assert await get(first, 0, 800) == b"page-0-800", "the page index is part of the key"
    assert await get(first, 1, 800) == b"page-1-800"

    await put(first, 0, 800, b"page-0-800-redrawn")
    assert await get(first, 0, 800) == b"page-0-800-redrawn", (
        "a redraw must replace the page, not keep the stale raster"
    )

    await put(second, 0, 800, b"other-document")
    removed = await delete_document(first)
    assert isinstance(removed, int), "delete_document must return the number of pages removed"
    assert removed == 3, f"delete_document removed {removed} pages, expected 3"
    assert await get(first, 0, 800) is None
    assert await get(first, 0, 1600) is None
    assert await get(first, 1, 800) is None
    assert await get(second, 0, 800) == b"other-document", "delete_document leaked another document"
    assert await delete_document(first) == 0, "a repeated delete must be a no-op"
    assert await delete_document(_sha256(b"never cached")) == 0, (
        "an unknown document must yield 0, not an error"
    )


def check_layout_store(store: object) -> None:
    """`LayoutStore`: versions are whole pages, a stale revision is refused, deletes scoped.

    Catches `versions()` returning None for an unknown document instead of an empty tuple,
    a stale `expected_revision` overwriting the current page (data loss on overwrite), a
    delete that removes another page or document, and a `forget` that is not idempotent.
    """
    versions = _sync_method(store, "versions")
    revision = _sync_method(store, "revision")
    history = _sync_method(store, "history")
    put = _sync_method(store, "put")
    delete = _sync_method(store, "delete")
    forget = _sync_method(store, "forget")

    document = "conformance-layout-doc"
    other = "conformance-layout-other"

    empty = versions(document)
    assert empty == (), "an unknown document must yield an empty tuple, not None"
    assert revision(document, 0) == 0, "an uncorrected page must be revision 0"

    first = put(document, _page(0, "first"), expected_revision=0, author="conformance")
    assert isinstance(first, PageVersion), "put must return a PageVersion"
    assert (first.document_id, first.page_index, first.revision) == (document, 0, 1), (
        "put must return the version it stored"
    )
    assert versions(document) == (first,), "put must store the version it returned"
    assert revision(document, 0) == 1, "revision must report the stored version"

    before = versions(document)
    refused = _refused(
        lambda: put(document, _page(0, "stale"), expected_revision=0, author="stale")
    )
    assert refused, "a stale expected_revision must be refused"
    assert versions(document) == before, "a stale write must not change the stored version"
    assert versions(document)[0].page.blocks[0].text == "first", (
        "a stale write overwrote the correction"
    )

    second = put(document, _page(0, "second"), expected_revision=1, author="conformance")
    assert second.revision == 2, "the writer that saw revision 1 must land on revision 2"
    assert revision(document, 0) == 2

    put(document, _page(1, "page one"), expected_revision=0, author="conformance")
    put(other, _page(0, "other"), expected_revision=0, author="conformance")

    raw_events = history(50)
    assert isinstance(raw_events, tuple), "history must return a tuple, not None"
    events = cast("tuple[Any, ...]", raw_events)
    assert any(event.document_id == document and event.action == "put" for event in events), (
        "history must record a put"
    )

    removed = delete(document, 0, expected_revision=2)
    assert removed == 2, "delete must return the revision it dropped"
    assert revision(document, 0) == 0
    remaining = versions(document)
    assert [version.page_index for version in remaining] == [1], "delete removed the wrong page"

    dropped = forget(document)
    assert isinstance(dropped, int), "forget must return the dropped count as an int"
    assert dropped == 1, "forget must return the dropped count"
    assert versions(document) == (), "forget must drop the document's versions"
    assert versions(other) != (), "forget leaked another document"
    assert forget(document) == 0, "a repeated forget must be a no-op"


async def check_document_cache(cache: object) -> None:
    """`DocumentCache`: (content hash, engine fingerprint) key, replace, scoped delete.

    Catches a put that keeps the old IR for the same key (data loss on overwrite), a key
    that ignores the fingerprint or the content hash, a delete that leaves other
    fingerprints behind or scrubs another document, and a repeated delete that fails.
    """
    get = _async_method(cache, "get")
    put = _async_method(cache, "put")
    delete = _async_method(cache, "delete")
    _async_method(cache, "aclose")  # presence only: lifecycle belongs to the owner

    first_hash = _sha256(b"cache document one")
    second_hash = _sha256(b"cache document two")
    first = _document(first_hash, "first.pdf")
    second = _document(second_hash, "second.pdf")
    redrawn = first.model_copy(update={"attrs": {**first.attrs, "mode": "redrawn"}})

    assert await get(first_hash, "fp-1") is None, "a cache miss must be None"
    await put(first_hash, "fp-1", first)
    assert await get(first_hash, "fp-1") == first, "the cache did not round-trip the IR"
    assert await get(first_hash, "fp-2") is None, "the engine fingerprint is part of the key"
    assert await get(second_hash, "fp-1") is None, "the content hash is part of the key"

    await put(first_hash, "fp-2", first)
    await put(second_hash, "fp-1", second)
    await put(first_hash, "fp-1", redrawn)
    replaced = await get(first_hash, "fp-1")
    assert replaced is not None, "the replaced row disappeared"
    assert replaced.attrs.get("mode") == "redrawn", (
        "put must replace the row for the same key, not keep the old IR"
    )

    await delete(first_hash)
    assert await get(first_hash, "fp-1") is None
    assert await get(first_hash, "fp-2") is None, "delete must drop every fingerprint of a hash"
    assert await get(second_hash, "fp-1") == second, "delete leaked another document"
    await delete(first_hash)  # a missing row is a no-op
    assert await get(second_hash, "fp-1") == second, "a repeated delete removed another document"
