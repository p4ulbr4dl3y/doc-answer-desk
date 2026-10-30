"""Unlimited-OCR-2 wire format: parser for `<PAGE><BLOCK>type[...]<FORK>text`.

The format is shared by the OCR plugin that produces it and by the eval replay that
re-reads recorded pages, so it lives in a library both may depend on. The parser is
pure: no I/O, no model, no knowledge of the engine.
"""

from __future__ import annotations

from .parser import ParsedBlock, ParsedPage, ParseError, parse_bbox, parse_pages

__all__ = [
    "ParseError",
    "ParsedBlock",
    "ParsedPage",
    "parse_bbox",
    "parse_pages",
]
