"""Plain text parser with conservative heading/list structure, plus Markdown re-export."""

from __future__ import annotations

import re
from typing import Final

from ocrrag_core import Block, BlockType, Page, PermanentError, TableCell, TableData, TableRow

from .encoding import decode_text_bytes
from .fidelity import FidelityReport
from .markdown import parse_markdown

MAX_TXT_CHARS: Final[int] = 16 * 1024 * 1024
_NUMBERED_HEADING_RE: Final = re.compile(
    r"^(?:(?:Раздел|Глава|Статья|Приложение|Часть|Section|Chapter|Part)\s+[\dIVXLCDM]+(?:\.\d+)*\.?"
    r"|\d+(?:\.\d+)+\.?)\s+\S+",
    re.IGNORECASE,
)
_LIST_LINE_RE: Final = re.compile(r"^\s*(?:[-*•—]|\d+[.)])\s+\S+")
_ASCII_RULE_RE: Final = re.compile(r"^\s*\+[-=+]+\+\s*$|^\s*\|(?:\s*:?-{2,}:?\s*\|)+\s*$")


def _parse_ascii_table(para: str) -> TableData | None:
    lines = [ln.strip() for ln in para.splitlines() if ln.strip()]
    if len(lines) < 2:
        return None
    data_lines: list[list[str]] = []
    for ln in lines:
        if _ASCII_RULE_RE.match(ln):
            continue
        if not (ln.startswith("|") and ln.endswith("|") and ln.count("|") >= 3):
            return None
        cells = [c.strip() for c in ln.strip("|").split("|")]
        data_lines.append(cells)
    if len(data_lines) < 2:
        return None
    col_counts = {len(r) for r in data_lines}
    if len(col_counts) != 1 or next(iter(col_counts)) < 2:
        return None
    rows = tuple(
        TableRow(
            cells=tuple(TableCell(text=cell, header=(r_idx == 0)) for cell in row),
        )
        for r_idx, row in enumerate(data_lines)
    )
    return TableData(rows=rows)


def _classify_txt_paragraph(para: str) -> BlockType:
    """Conservatively classify unambiguous plain-text headings and lists."""
    lines = [ln.strip() for ln in para.splitlines() if ln.strip()]
    if not lines:
        return "text"

    # Multi-line (or >=2 items) where EVERY line starts with an explicit bullet/number marker
    if len(lines) >= 2 and all(_LIST_LINE_RE.match(ln) is not None for ln in lines):
        return "list"

    # Single short line without sentence-ending punctuation
    if len(lines) == 1:
        line = lines[0]
        if len(line) <= 120 and not line.endswith((".", ";", ",", "!", "?")):
            if _NUMBERED_HEADING_RE.match(line):
                return "title"
            letters = [ch for ch in line if ch.isalpha()]
            if len(letters) >= 4 and all(ch.isupper() for ch in letters):
                return "title"

    return "text"


def parse_txt(
    data: bytes,
    doc_id: str,
    report: FidelityReport | None = None,
) -> list[Page]:
    """Parse plain text bytes into ordered paragraph, title and list blocks."""
    text, _ = decode_text_bytes(data, report=report)
    if len(text) > MAX_TXT_CHARS:
        raise PermanentError(f"TXT length limit exceeded: > {MAX_TXT_CHARS} chars")

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_paras = [p.strip() for p in re.split(r"\n\s*\n", normalized)]
    blocks: list[Block] = []
    block_idx = 0
    for para in raw_paras:
        if not para:
            continue
        ascii_tbl = _parse_ascii_table(para)
        if ascii_tbl is not None:
            blocks.append(
                Block(
                    id=f"{doc_id}-p0-b{block_idx}",
                    type="table",
                    text=ascii_tbl.text(),
                    tables=(ascii_tbl,),
                )
            )
            block_idx += 1
            continue
        kind = _classify_txt_paragraph(para)
        blocks.append(
            Block(
                id=f"{doc_id}-p0-b{block_idx}",
                type=kind,
                text=para,
            )
        )
        block_idx += 1
    return [Page(index=0, ordered=True, blocks=tuple(blocks))]


__all__ = ["MAX_TXT_CHARS", "parse_markdown", "parse_txt"]
