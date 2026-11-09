"""Facade for extracting structured Document IR from office and text formats."""

from __future__ import annotations

import hashlib
from typing import Final

from ocrrag_core import Document, RawDoc, UnsupportedFormat, resolve_title

from .csv import parse_csv
from .docx import parse_docx
from .text import parse_markdown, parse_txt
from .xlsx import parse_xlsx

DOCX_MEDIA_TYPE: Final = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MEDIA_TYPE: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV_MEDIA_TYPE: Final = "text/csv"
MARKDOWN_MEDIA_TYPE: Final = "text/markdown"
PLAIN_TEXT_MEDIA_TYPE: Final = "text/plain"

OFFICE_AND_TEXT_MEDIA_TYPES: Final = frozenset(
    {
        DOCX_MEDIA_TYPE,
        XLSX_MEDIA_TYPE,
        CSV_MEDIA_TYPE,
        MARKDOWN_MEDIA_TYPE,
        PLAIN_TEXT_MEDIA_TYPE,
        "text/x-markdown",
        "text/x-csv",
    }
)


def is_office_or_text(media_type: str) -> bool:
    """Return True if media_type is a supported office or text format."""
    if not media_type:
        return False
    norm = media_type.split(";")[0].strip().lower()
    return norm in OFFICE_AND_TEXT_MEDIA_TYPES


def extract_office_document(raw: RawDoc) -> Document:
    """Extract structured Document IR directly from office or text bytes."""
    sha = raw.content_hash or hashlib.sha256(raw.data).hexdigest()
    doc_id = sha[:16]
    norm_type = raw.media_type.split(";")[0].strip().lower() if raw.media_type else ""

    uri_lower = raw.uri.lower() if raw.uri else ""

    if norm_type == DOCX_MEDIA_TYPE or (not norm_type and uri_lower.endswith(".docx")):
        pages = parse_docx(raw.data, doc_id)
        effective_media_type = DOCX_MEDIA_TYPE
    elif norm_type == XLSX_MEDIA_TYPE or (not norm_type and uri_lower.endswith(".xlsx")):
        pages = parse_xlsx(raw.data, doc_id)
        effective_media_type = XLSX_MEDIA_TYPE
    elif (
        norm_type in (CSV_MEDIA_TYPE, "text/x-csv")
        or (norm_type == PLAIN_TEXT_MEDIA_TYPE and uri_lower.endswith(".csv"))
        or (not norm_type and uri_lower.endswith(".csv"))
    ):
        pages = parse_csv(raw.data, doc_id)
        effective_media_type = CSV_MEDIA_TYPE
    elif (
        norm_type in (MARKDOWN_MEDIA_TYPE, "text/x-markdown")
        or (norm_type == PLAIN_TEXT_MEDIA_TYPE and uri_lower.endswith((".md", ".markdown")))
        or (not norm_type and uri_lower.endswith((".md", ".markdown")))
    ):
        pages = parse_markdown(raw.data, doc_id)
        effective_media_type = MARKDOWN_MEDIA_TYPE
    elif norm_type == PLAIN_TEXT_MEDIA_TYPE or (not norm_type and uri_lower.endswith(".txt")):
        pages = parse_txt(raw.data, doc_id)
        effective_media_type = PLAIN_TEXT_MEDIA_TYPE
    else:
        raise UnsupportedFormat(f"unsupported office or text format: {raw.media_type!r}")

    title, title_source, heading = resolve_title(pages)
    return Document(
        id=doc_id,
        source=raw.uri,
        content_hash=sha,
        media_type=effective_media_type,
        title=title,
        title_source=title_source,
        heading=heading,
        pages=tuple(pages),
        attrs={"extractor": "office"},
    )
