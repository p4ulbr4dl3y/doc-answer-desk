"""The document's own name: one extraction at ingest, no guessing afterwards.

OCR engines label the heading block with `type="title"`; the first usable one is the title.
The core normalizes it and stores it on the document (ADR-0032), so a list endpoint does not
need to read pages and a client never parses a file name into a title.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

from .types import Page, TitleSource

MAX_TITLE_LENGTH = 300

_WHITESPACE = re.compile(r"\s+")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def normalize_title(text: str) -> str:
    """A title is one line of visible text.

    Whitespace collapses to single spaces, control characters disappear and the result must
    contain a letter, fit in `MAX_TITLE_LENGTH` and not look like markup. A value that
    fails is not a title: returning "" lets the caller show the file name instead of half a
    heading.
    """
    value = _CONTROL.sub("", unicodedata.normalize("NFC", text))
    value = _WHITESPACE.sub(" ", value).strip()
    if not value or len(value) > MAX_TITLE_LENGTH:
        return ""
    if not any(char.isalpha() for char in value):
        return ""
    if "<" in value or ">" in value:
        return ""
    return value


def document_title(pages: Sequence[Page]) -> str:
    """The first `title` block the engine emitted, normalized; "" when there is none.

    "First" is policy, not a guess: the engine already decided what a heading is, and
    reading order is the only order that matters. Running titles repeat on every page and
    are typed `header`, so they never win.
    """
    for page in pages:
        for block in page.blocks:
            if block.type == "title":
                title = normalize_title(block.text)
                if title:
                    return title
    return ""


def resolve_title(pages: Sequence[Page], supplied: str = "") -> tuple[str, TitleSource, str]:
    """`(title, title_source, heading)` with the uploader first and OCR second.

    A name typed by the uploader is data, not an inference: it wins even when the OCR
    found a heading. `heading` is always the OCR block, so overriding the display name
    never destroys what the document calls itself (ADR-0033). An unusable supplied value
    (markup, no letters, too long) is ignored rather than repaired.
    """
    heading = document_title(pages)
    value = normalize_title(supplied)
    if value:
        return value, "uploader", heading
    if heading:
        return heading, "ocr", heading
    return "", "", ""
