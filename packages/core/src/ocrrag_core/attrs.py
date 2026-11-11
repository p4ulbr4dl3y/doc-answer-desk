"""Which document attributes are tags a person set, and which are the engine's provenance.

`Document.attrs` carries two kinds of keys with different audiences. An OCR engine writes
`ocr`, `mode`, `dpi` and `size`: they describe the reading itself and need not be copied
into every chunk. A tag a person attaches with `update_document_meta` is a filter, and it
must reach every chunk, because `StoreFilter(attrs=...)` reads chunk rows (store@7,
ADR-0036). Every write path uses the same split, so a re-index cannot silently drop a tag.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

# Keys an OCR engine puts on the document it returns. A new engine that adds one more
# provenance key belongs here: the set is the one place the split is defined.
SYSTEM_ATTR_KEYS: Final = frozenset({"ocr", "mode", "dpi", "size"})


def user_attrs(attrs: Mapping[str, str]) -> dict[str, str]:
    """The tags a person set, without the engine's own provenance keys."""
    return {
        key: value
        for key, value in attrs.items()
        if key not in SYSTEM_ATTR_KEYS and not key.startswith(("hybrid.", "ocr.confidence."))
    }


def merge_user_attrs(fresh: Mapping[str, str], previous: Mapping[str, str]) -> dict[str, str]:
    """Fresh engine provenance plus the tags that were already on the document.

    A re-read or a re-ingest replaces what the engine said; it is not a reason to lose a
    tag. Only user keys are carried over, so switching engines does not leave the old
    engine's `size`/`mode` behind on the new document.
    """
    return {**fresh, **user_attrs(previous)}


_PAGE_PROVENANCE: Final = ("hybrid.", "ocr.confidence.")


def reread_page_attrs(
    previous: Mapping[str, str], reading: Mapping[str, str], index: int, pages: int
) -> dict[str, str]:
    """A document's attrs after one page was read again: that page's provenance is the new one.

    The engine reads the page as a one-page document, so its diagnostics come back at the
    document level (`hybrid.route`) or for page 0. A paged document keeps them per page
    (`hybrid.page.3.route`); without this the store would go on saying how the *old*
    reading of the page was made. A reading with no diagnostics changes nothing, and
    tags a person set are never touched.
    """
    fresh = {key: value for key, value in reading.items() if key.startswith(_PAGE_PROVENANCE)}
    if not fresh:
        return dict(previous)
    paged = pages > 1 or any(key.startswith("hybrid.page.") for key in previous)
    if not paged:
        kept = {
            key: value for key, value in previous.items() if not key.startswith(_PAGE_PROVENANCE)
        }
        return {**kept, **fresh}
    mine = (f"hybrid.page.{index}.", f"ocr.confidence.page.{index}.")
    attrs = {key: value for key, value in previous.items() if not key.startswith(mine)}
    for key, value in fresh.items():
        if key.startswith("ocr.confidence.page.0."):
            attrs[f"ocr.confidence.page.{index}." + key.removeprefix("ocr.confidence.page.0.")] = (
                value
            )
        elif key.startswith("hybrid.") and not key.startswith("hybrid.page."):
            attrs[f"hybrid.page.{index}." + key.removeprefix("hybrid.")] = value
    # `ocr: digital` means every page came from the text layer; one page no longer did.
    if (
        attrs.get("ocr") == "digital"
        and attrs.get(f"hybrid.page.{index}.route", "digital") != "digital"
    ):
        attrs["ocr"] = "hybrid"
    return attrs


__all__ = ["SYSTEM_ATTR_KEYS", "merge_user_attrs", "reread_page_attrs", "user_attrs"]
