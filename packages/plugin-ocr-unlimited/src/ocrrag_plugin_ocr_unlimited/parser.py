"""Parser for Unlimited-OCR-2 output: `<PAGE><BLOCK>type[x0,y0,x1,y1]<FORK>text`.

Pure functions, no I/O, no model. Coordinates are the model's 0-1000 page frame;
conversion to pixels happens in the engine, so this stays testable on saved pages.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ocrrag_core.types import BlockType

PAGE_MARKER = "<PAGE>"
BLOCK_MARKER = "<BLOCK>"
FORK_MARKER = "<FORK>"

PAGE_RE = re.compile(re.escape(PAGE_MARKER))
# `<｜end▁of▁sentence｜>`: a control token the server emits because the markers must stay
# visible (`skip_special_tokens=false`). It is never part of a page's text.
SPECIAL_RE = re.compile(r"<\uff5c[^\uff5c\n]{0,40}\uff5c>")
BLOCK_RE = re.compile(
    re.escape(BLOCK_MARKER)
    + r"(?P<type>[a-z_]+)"
    # `title<LEVEL1>`, `text<LEVEL2>`: the checkpoint tags heading levels inline.
    + r"(?:<LEVEL\d+>)?"
    + r"\[(?P<x0>-?\d+),\s*(?P<y0>-?\d+),\s*"
    + r"(?P<x1>-?\d+),\s*(?P<y1>-?\d+)\]"
    + re.escape(FORK_MARKER)
    + r"(?P<text>.*?)(?=(?:"
    + re.escape(BLOCK_MARKER)
    + r")|$)",
    re.DOTALL,
)

TO_BLOCK_TYPE: dict[str, BlockType] = {
    "text": "text",
    "title": "title",
    "header": "header",
    "footer": "footer",
    "page_number": "page_number",
    "page_footnote": "footnote",
    "image": "figure",
    "image_caption": "caption",
    "table": "table",
    "equation": "formula",
    "list": "list",
    "other": "other",
}


class ParseError(ValueError):
    """The model emitted something we refuse to guess about."""


@dataclass(frozen=True)
class ParsedBlock:
    type: BlockType
    bbox: tuple[int, int, int, int]
    text: str


@dataclass(frozen=True)
class ParsedPage:
    index: int
    blocks: tuple[ParsedBlock, ...]


def parse_pages(
    text: str,
    *,
    first_index: int = 0,
    allow_missing_marker: bool = False,
) -> tuple[ParsedPage, ...]:
    """Split one model response into pages of blocks.

    `allow_missing_marker` exists because llama.cpp strips the special `<PAGE>` token
    from the output stream: a single-page request then starts straight at `<BLOCK>`.
    With several pages expected the marker is mandatory — splitting blind would
    silently shift page boundaries.

    Raises ParseError when structure is inconsistent: a silent partial parse would
    drop document content and look like a successful OCR.
    """
    if PAGE_MARKER not in text:
        if not allow_missing_marker:
            raise ParseError(f"response has no {PAGE_MARKER} marker: {_preview(text)}")
        if BLOCK_MARKER not in text:
            raise ParseError(
                f"response has neither {PAGE_MARKER} nor {BLOCK_MARKER}: {_preview(text)}"
            )
        return (ParsedPage(index=first_index, blocks=_parse_blocks(text)),)

    segments = PAGE_RE.split(text)[1:]
    pages: list[ParsedPage] = []
    for offset, segment in enumerate(segments):
        blocks = _parse_blocks(segment)
        pages.append(ParsedPage(index=first_index + offset, blocks=blocks))

    opened = text.count(BLOCK_MARKER)
    forked = text.count(FORK_MARKER)
    parsed = sum(len(page.blocks) for page in pages)
    if opened != forked or parsed != opened:
        raise ParseError(
            f"malformed blocks: {opened} {BLOCK_MARKER}, {forked} {FORK_MARKER}, "
            f"{parsed} parsed — response is truncated or corrupt"
        )
    return tuple(pages)


def _parse_blocks(segment: str) -> tuple[ParsedBlock, ...]:
    blocks: list[ParsedBlock] = []
    for match in BLOCK_RE.finditer(segment):
        raw_type = match.group("type")
        bbox = (
            int(match.group("x0")),
            int(match.group("y0")),
            int(match.group("x1")),
            int(match.group("y1")),
        )
        blocks.append(
            ParsedBlock(
                type=TO_BLOCK_TYPE.get(raw_type, "other"),
                bbox=bbox,
                text=_clean(match.group("text")),
            )
        )
    return tuple(blocks)


def _clean(text: str) -> str:
    lines = [line.rstrip() for line in SPECIAL_RE.sub("", text).strip().splitlines()]
    return "\n".join(lines).strip()


def _preview(text: str, limit: int = 120) -> str:
    flat = " ".join(text.split())
    return flat[:limit] + ("…" if len(flat) > limit else "")
