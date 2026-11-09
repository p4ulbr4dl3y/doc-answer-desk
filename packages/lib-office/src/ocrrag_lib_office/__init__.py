"""Office and text document extraction (DOCX, XLSX, CSV, Markdown, TXT)."""

from __future__ import annotations

from .csv import decode_csv_bytes, detect_delimiter, parse_csv
from .docx import parse_docx
from .extractor import (
    CSV_MEDIA_TYPE,
    DOCX_MEDIA_TYPE,
    MARKDOWN_MEDIA_TYPE,
    OFFICE_AND_TEXT_MEDIA_TYPES,
    PLAIN_TEXT_MEDIA_TYPE,
    XLSX_MEDIA_TYPE,
    extract_office_document,
    is_office_or_text,
)
from .security import (
    MAX_UNCOMPRESSED_BYTES,
    MAX_ZIP_ENTRIES,
    check_zip_bomb,
)
from .text import parse_markdown, parse_txt
from .xlsx import parse_xlsx

__all__ = [
    "CSV_MEDIA_TYPE",
    "DOCX_MEDIA_TYPE",
    "MARKDOWN_MEDIA_TYPE",
    "MAX_UNCOMPRESSED_BYTES",
    "MAX_ZIP_ENTRIES",
    "OFFICE_AND_TEXT_MEDIA_TYPES",
    "PLAIN_TEXT_MEDIA_TYPE",
    "XLSX_MEDIA_TYPE",
    "check_zip_bomb",
    "decode_csv_bytes",
    "detect_delimiter",
    "extract_office_document",
    "is_office_or_text",
    "parse_csv",
    "parse_docx",
    "parse_markdown",
    "parse_txt",
    "parse_xlsx",
]
