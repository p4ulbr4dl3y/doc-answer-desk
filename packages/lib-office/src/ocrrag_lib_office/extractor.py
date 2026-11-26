"""Facade for extracting structured Document IR from office, HTML and text formats."""

from __future__ import annotations

import hashlib
from pathlib import PurePosixPath
from typing import Final

from ocrrag_core import Document, RawDoc, UnsupportedFormat, resolve_title

from .csv import parse_csv
from .docx import parse_docx
from .fidelity import FidelityReport
from .html import parse_html
from .pptx import parse_pptx
from .text import parse_markdown, parse_txt
from .xlsx import parse_xlsx

DOCX_MEDIA_TYPE: Final = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MEDIA_TYPE: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX_MEDIA_TYPE: Final = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
CSV_MEDIA_TYPE: Final = "text/csv"
MARKDOWN_MEDIA_TYPE: Final = "text/markdown"
HTML_MEDIA_TYPE: Final = "text/html"
PLAIN_TEXT_MEDIA_TYPE: Final = "text/plain"

OFFICE_AND_TEXT_MEDIA_TYPES: Final = frozenset(
    {
        DOCX_MEDIA_TYPE,
        XLSX_MEDIA_TYPE,
        PPTX_MEDIA_TYPE,
        CSV_MEDIA_TYPE,
        MARKDOWN_MEDIA_TYPE,
        HTML_MEDIA_TYPE,
        PLAIN_TEXT_MEDIA_TYPE,
        "text/x-markdown",
        "text/x-csv",
        "application/xhtml+xml",
    }
)


def is_office_or_text(media_type: str) -> bool:
    """Return True if media_type is a supported office, HTML or text format."""
    if not media_type:
        return False
    norm = media_type.split(";")[0].strip().lower()
    return norm in OFFICE_AND_TEXT_MEDIA_TYPES


def _uri_filename_stem(uri: str) -> str:
    """Extract human filename stem from a local/relative file URI, skipping opaque schemes."""
    if not uri or uri.startswith(("upload:", "http://", "https://", "data:")):
        return ""
    name = PurePosixPath(uri.replace("\\", "/")).name
    if "." not in name:
        return ""
    stem = PurePosixPath(name).stem.strip()
    return stem if any(ch.isalpha() for ch in stem) else ""


def extract_office_document(raw: RawDoc) -> Document:
    """Extract structured Document IR directly from office, HTML or text bytes."""
    sha = raw.content_hash or hashlib.sha256(raw.data).hexdigest()
    doc_id = sha[:16]
    norm_type = raw.media_type.split(";")[0].strip().lower() if raw.media_type else ""
    uri_lower = raw.uri.lower() if raw.uri else ""
    report = FidelityReport(extractor="office")

    if norm_type == DOCX_MEDIA_TYPE or (not norm_type and uri_lower.endswith(".docx")):
        pages = parse_docx(raw.data, doc_id, report=report)
        effective_media_type = DOCX_MEDIA_TYPE
    elif norm_type == XLSX_MEDIA_TYPE or (not norm_type and uri_lower.endswith(".xlsx")):
        pages = parse_xlsx(raw.data, doc_id, report=report)
        effective_media_type = XLSX_MEDIA_TYPE
    elif norm_type == PPTX_MEDIA_TYPE or (not norm_type and uri_lower.endswith(".pptx")):
        pages = parse_pptx(raw.data, doc_id, report=report)
        effective_media_type = PPTX_MEDIA_TYPE
    elif (
        norm_type in (CSV_MEDIA_TYPE, "text/x-csv")
        or (norm_type == PLAIN_TEXT_MEDIA_TYPE and uri_lower.endswith(".csv"))
        or (not norm_type and uri_lower.endswith(".csv"))
    ):
        pages = parse_csv(raw.data, doc_id, report=report)
        effective_media_type = CSV_MEDIA_TYPE
    elif (
        norm_type in (MARKDOWN_MEDIA_TYPE, "text/x-markdown")
        or (norm_type == PLAIN_TEXT_MEDIA_TYPE and uri_lower.endswith((".md", ".markdown")))
        or (not norm_type and uri_lower.endswith((".md", ".markdown")))
    ):
        pages = parse_markdown(raw.data, doc_id, report=report)
        effective_media_type = MARKDOWN_MEDIA_TYPE
    elif (
        norm_type in (HTML_MEDIA_TYPE, "application/xhtml+xml")
        or (norm_type == PLAIN_TEXT_MEDIA_TYPE and uri_lower.endswith((".html", ".htm")))
        or (not norm_type and uri_lower.endswith((".html", ".htm")))
    ):
        pages = parse_html(raw.data, doc_id, report=report)
        effective_media_type = HTML_MEDIA_TYPE
    elif norm_type == PLAIN_TEXT_MEDIA_TYPE or (not norm_type and uri_lower.endswith(".txt")):
        pages = parse_txt(raw.data, doc_id, report=report)
        effective_media_type = PLAIN_TEXT_MEDIA_TYPE
    else:
        raise UnsupportedFormat(f"unsupported office or text format: {raw.media_type!r}")

    title, title_source, heading = resolve_title(pages)
    if report.frontmatter_title:
        title = report.frontmatter_title
        title_source = "ocr"
    else:
        stem = _uri_filename_stem(raw.uri)
        if stem and (not title or (title.lower() in stem.lower() and len(stem) > len(title))):
            title = stem
            title_source = "ocr"

    return Document(
        id=doc_id,
        source=raw.uri,
        content_hash=sha,
        media_type=effective_media_type,
        title=title,
        title_source=title_source,
        heading=heading,
        pages=tuple(pages),
        attrs=report.to_attrs(),
    )
