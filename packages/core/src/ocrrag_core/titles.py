"""The document's own heading and the name it is shown under: two facts, not one.

OCR engines label the heading block with `type="title"`; the first usable one is the
document's heading. The core normalizes it and stores it on the document (ADR-0032), so a
list endpoint does not need to read pages. A heading is what the page says, not what the
document is called: the name on screen is the one a person typed, else the file
(ADR-0091), and the heading is offered beside it for a person to adopt.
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


def document_display_name(
    title: str = "",
    heading: str = "",
    source_name: str = "",
    source: str = "",
    document_id: str = "",
    *,
    title_source: TitleSource,
) -> str:
    """The one name a document has on screen, wherever it is printed.

    The precedence used to be spelled out three times — in the browser, in the corpus
    cursor and in the CLI — and the three disagreed. It is decided here, once.

    A name a person typed (`title_source == "uploader"`) wins: it was given on purpose.
    Next is the file — its last path segment, the part that tells two scans apart and the
    one name the person who added it has already seen. What the OCR read as a heading is
    not a name (ADR-0091): the first `title` block of a form is as often the letterhead,
    «УТВЕРЖДАЮ» or «Приложение № 2», a hundred contracts share one, and a misread letter
    in it would be the most visible mistake on the screen. It is used only where there is
    no file to name the document by; `title` with any other provenance is the same OCR
    reading under an older column. The id is the last honest answer. A slug is never
    prettified and no text is ever taken from the body (ADR-0032).

    `title_source` is required: a caller that forgot it would silently demote a typed name.
    """
    if title_source == "uploader" and title.strip():
        return title.strip()
    for candidate in (source_name, source):
        name = file_label(candidate)
        if name:
            return name
    return heading.strip() or title.strip() or document_id.strip()


def heading_offer(title: str, title_source: TitleSource, heading: str) -> str:
    """The heading a person may adopt as the name, or "" when there is nothing to offer.

    There is an offer while nobody has named the document and the OCR read a usable
    heading. A typed name ends it — including a typed name equal to the heading, which is
    how an adopted heading stops being offered.
    """
    if title_source == "uploader" and title.strip():
        return ""
    return normalize_title(heading or title)


# The address our ingest writes next to a file name: `-2bbc1a2a`, `_e408e9e9e2`.
_INGEST_HASH = re.compile(r"(?:^|[-_])([0-9a-f]{8,16})$")


def _looks_like_date(run: str) -> bool:
    """A run of eight digits that is a real calendar date. `01122025` is a date, not a hash."""
    if not re.fullmatch(r"\d{8}", run):
        return False

    def valid(day: int, month: int, year: int) -> bool:
        return 1 <= day <= 31 and 1 <= month <= 12 and 1900 <= year <= 2199

    return valid(int(run[:2]), int(run[2:4]), int(run[4:])) or valid(
        int(run[6:]), int(run[4:6]), int(run[:4])
    )


def file_label(source: str) -> str:
    """The part of a source that names the file, and nothing that addresses it.

    A connector writes `pipeline__host__name-hash.pdf` and our own ingest appends a content
    hash to stored names. Neither is part of what a reader calls the document, so the last
    path segment, the last `__` segment and the trailing hash are dropped. The client used
    to do exactly this while assembling a name — the difference being that the corpus cursor
    and the CLI did not, and the three then disagreed about the same document.
    """
    name = source.replace("\\", "/").rsplit("/", 1)[-1].strip()
    name = name.split("__")[-1].strip()
    if not name:
        return ""
    dot = name.rfind(".")
    stem, ext = (name[:dot], name[dot:]) if dot > 0 else (name, "")
    # Two hashes can stack (`Constitution_e408e9e9e2-7d71dc6d`): strip until nothing moves.
    while True:
        found = _INGEST_HASH.search(stem)
        if not found or found.start() == 0 or _looks_like_date(found.group(1)):
            break
        stem = stem[: found.start()]
    return stem + ext
