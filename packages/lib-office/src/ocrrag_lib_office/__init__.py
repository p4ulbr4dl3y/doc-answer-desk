"""Office, HTML and text document extraction (DOCX, XLSX, PPTX, CSV, Markdown, HTML, TXT)."""

from __future__ import annotations

from .csv import (
    MAX_CSV_ROWS,
    MAX_CSV_ROWS_PER_PAGE,
    decode_csv_bytes,
    detect_delimiter,
    detect_has_header,
    parse_csv,
)
from .docx import MAX_DOCX_BLOCKS, parse_docx
from .encoding import decode_text_bytes
from .extractor import (
    CSV_MEDIA_TYPE,
    DOCX_MEDIA_TYPE,
    HTML_MEDIA_TYPE,
    MARKDOWN_MEDIA_TYPE,
    OFFICE_AND_TEXT_MEDIA_TYPES,
    PLAIN_TEXT_MEDIA_TYPE,
    PPTX_MEDIA_TYPE,
    XLSX_MEDIA_TYPE,
    extract_office_document,
    is_office_or_text,
)
from .fidelity import MAX_ATTR_CHARS, FidelityReport
from .html import MAX_HTML_CHARS, parse_html
from .markdown import MAX_MARKDOWN_CHARS, parse_markdown
from .pptx import MAX_PPTX_SLIDES, parse_pptx
from .security import (
    MAX_UNCOMPRESSED_BYTES,
    MAX_ZIP_ENTRIES,
    check_zip_bomb,
)
from .text import MAX_TXT_CHARS, parse_txt
from .xlsx import (
    MAX_XLSX_CELLS,
    MAX_XLSX_ROWS_PER_BLOCK,
    format_xlsx_value,
    parse_xlsx,
)

__all__ = [
    "CSV_MEDIA_TYPE",
    "DOCX_MEDIA_TYPE",
    "HTML_MEDIA_TYPE",
    "MARKDOWN_MEDIA_TYPE",
    "MAX_ATTR_CHARS",
    "MAX_CSV_ROWS",
    "MAX_CSV_ROWS_PER_PAGE",
    "MAX_DOCX_BLOCKS",
    "MAX_HTML_CHARS",
    "MAX_MARKDOWN_CHARS",
    "MAX_PPTX_SLIDES",
    "MAX_TXT_CHARS",
    "MAX_UNCOMPRESSED_BYTES",
    "MAX_XLSX_CELLS",
    "MAX_XLSX_ROWS_PER_BLOCK",
    "MAX_ZIP_ENTRIES",
    "OFFICE_AND_TEXT_MEDIA_TYPES",
    "PLAIN_TEXT_MEDIA_TYPE",
    "PPTX_MEDIA_TYPE",
    "XLSX_MEDIA_TYPE",
    "FidelityReport",
    "check_zip_bomb",
    "decode_csv_bytes",
    "decode_text_bytes",
    "detect_delimiter",
    "detect_has_header",
    "extract_office_document",
    "format_xlsx_value",
    "is_office_or_text",
    "parse_csv",
    "parse_docx",
    "parse_html",
    "parse_markdown",
    "parse_pptx",
    "parse_txt",
    "parse_xlsx",
]
