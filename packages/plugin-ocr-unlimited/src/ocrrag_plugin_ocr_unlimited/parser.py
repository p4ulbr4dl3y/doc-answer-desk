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
# The box is captured loosely on purpose: the model sometimes writes `[92. 303, …]`,
# `[138,, 661, …]` or drops a separator. Geometry is optional in the IR, so a malformed
# box must cost the box, not the page. `[^\]<\n]*` keeps the match inside one header and
# stops a missing `]` from swallowing the next block.
BLOCK_RE = re.compile(
    re.escape(BLOCK_MARKER)
    + r"(?P<type>[a-z_]+)"
    # `title<LEVEL1>`, `text<LEVEL2>`: the checkpoint tags heading levels inline.
    + r"(?:<LEVEL\d+>)?"
    + r"\[(?P<box>[^\]<\n]*)\]"
    + re.escape(FORK_MARKER)
    + r"(?P<text>.*?)(?=(?:"
    + re.escape(BLOCK_MARKER)
    + r")|$)",
    re.DOTALL,
)
NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")


def parse_bbox(raw: str) -> tuple[int, int, int, int] | None:
    """Four ordered, non-negative integers from the model's 0-1000 frame, or nothing.

    Exactly four numbers are required and they must describe a box: a merged or negative
    value is dropped instead of guessed at. Refusing here keeps a broken coordinate out of
    the IR while the block text survives.
    """
    numbers = [float(match.group()) for match in NUMBER_RE.finditer(raw)]
    if len(numbers) != 4:
        return None
    x0, y0, x1, y1 = (round(value) for value in numbers)
    if min(x0, y0, x1, y1) < 0 or x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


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
    bbox: tuple[int, int, int, int] | None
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
    drop document content and look like a successful OCR. A malformed *box* is not
    structural damage: the block keeps its text and loses geometry (`bbox=None`),
    because the IR treats geometry as optional and a page is worth more than a rectangle.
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
        blocks.append(
            ParsedBlock(
                type=TO_BLOCK_TYPE.get(match.group("type"), "other"),
                bbox=parse_bbox(match.group("box")),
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
