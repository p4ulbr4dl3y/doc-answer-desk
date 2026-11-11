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


__all__ = ["SYSTEM_ATTR_KEYS", "merge_user_attrs", "user_attrs"]
