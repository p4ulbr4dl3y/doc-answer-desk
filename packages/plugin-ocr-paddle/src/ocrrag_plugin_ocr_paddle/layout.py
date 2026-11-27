"""Reading order, table grounding and page assembly for the paddle engine.

These are pure functions over the lines and regions a backend returns; keeping them apart
from `PaddleOcr` lets the engine stay a coordinator and keeps the layout rules testable
without a paddle install.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Final

from ocrrag_core import BBox, Block, Page
from ocrrag_lib_pdf import RenderedPage
from ocrrag_lib_uocr_format import parse_tables

from .raster import _bbox, _clamp01

if TYPE_CHECKING:
    from .engine import Line

WORD_RE = re.compile(r"\w+", re.UNICODE)
# Word-order agreement a table's markup must reach with the lines the detector read. Real
# tables score 0.91-0.99: rows are read the same way by both. A whole page of prose that
# the layout model labels a table scores 0.46-0.78 - same words, different order.
TABLE_ORDER: Final = 0.85


def _owners(boxes: Sequence[BBox], lines: Sequence[Line]) -> list[int | None]:
    """The region each line's centre falls in, or `None` when no region contains it.

    Smallest containing box wins, so a field drawn inside a paragraph does not donate its
    text to the paragraph. A line the layout model missed stays unowned instead of being
    pulled into a neighbour: it keeps its place in the page and its plain `text` type.
    """
    owners: list[int | None] = []
    for line in lines:
        candidate: int | None = None
        candidate_area = math.inf
        for index, box in enumerate(boxes):
            if not _contains(box, line.bbox):
                continue
            area = box.width * box.height
            if area < candidate_area:
                candidate, candidate_area = index, area
        owners.append(candidate)
    return owners


def _contains(box: BBox, line: tuple[float, float, float, float]) -> bool:
    x0, y0, x1, y1 = line
    centre_x, centre_y = (x0 + x1) / 2, (y0 + y1) / 2
    return box.x0 <= centre_x <= box.x1 and box.y0 <= centre_y <= box.y1


def _runs(owners: Sequence[int | None]) -> list[list[int]]:
    """Consecutive lines with the same owner, in detection order.

    Detection order is already a reading order and it is the one callers see in line mode;
    regrouping by region instead reorders forms and two-column signature blocks.
    """
    runs: list[list[int]] = []
    for index, owner in enumerate(owners):
        if runs and owners[runs[-1][0]] == owner:
            runs[-1].append(index)
        else:
            runs.append([index])
    return runs


def _table_covers(html: str, lines: Sequence[Line]) -> bool:
    """Whether the table markup carries the text the page detector read for the region.

    Cell detection runs on the region crop, and it fails in three ways that all cost text:
    it drops rows the page-wide detector saw (a 1600-character form became 1400), it
    duplicates cells, and it reorders them. Structure is only worth having when it does not
    cost text, so the markup must carry the same words in the same order as the lines;
    anything else falls back to the lines with `type="table"`.

    A region the layout model calls a table but that is really a page of prose fails on all
    three counts, which is the point: markup is structure for a table, not a way to shuffle
    a page.
    """
    markup = " ".join(table.text() for table in parse_tables(html))
    if not markup:
        return False
    known = _words(markup)
    seen = _words(_join_lines(lines))
    if not seen:
        return False
    tolerance = max(1, len(seen) // 50)
    counts_known, counts_seen = Counter(known), Counter(seen)
    if sum((counts_seen - counts_known).values()) > tolerance:
        return False  # rows the page detector read are missing from the markup
    if sum((counts_known - counts_seen).values()) > tolerance:
        return False  # cells duplicated by the crop parser
    return _similarity(seen, known) >= TABLE_ORDER


def _words(text: str) -> list[str]:
    """Words and numbers only: `« 14 »`, `14.` and `14` must not read as different."""
    return WORD_RE.findall(text.casefold())


def _similarity(seen: Sequence[str], known: Sequence[str]) -> float:
    """How much of the two word sequences matches, in order (difflib ratio)."""
    return SequenceMatcher(None, seen, known, autojunk=False).ratio()


def _by_position(blocks: Sequence[Block], box: BBox) -> int:
    """Where a block with no text belongs among blocks already in reading order."""
    for index, block in enumerate(blocks):
        if block.bbox is not None and block.bbox.y0 > box.y0:
            return index
    return len(blocks)


def _union_bbox(lines: Sequence[Line], *, width: int, height: int) -> BBox | None:
    boxes = [_bbox(line.bbox, width=width, height=height) for line in lines]
    boxes = [box for box in boxes if box is not None]
    if not boxes:
        return None
    return BBox(
        x0=min(box.x0 for box in boxes),
        y0=min(box.y0 for box in boxes),
        x1=max(box.x1 for box in boxes),
        y1=max(box.y1 for box in boxes),
    )


def _page(sha: str, rendered: RenderedPage, lines: Sequence[Line]) -> Page:
    blocks: list[Block] = []
    for position, line in enumerate(lines):
        text = line.text.strip()
        if not text:
            continue  # the detector saw a line but rec had nothing to add
        bbox = _bbox(line.bbox, width=rendered.width, height=rendered.height)
        blocks.append(
            Block(
                id=f"{sha[:8]}-p{rendered.index}-b{position}",
                type="text",
                text=text,
                bbox=bbox,
                confidence=_clamp01(line.confidence),
            )
        )
    return Page(
        index=rendered.index,
        width=rendered.width,
        height=rendered.height,
        blocks=tuple(blocks),
    )


def _join_lines(lines: Sequence[Line]) -> str:
    """One paragraph from the lines of a block, in detection order.

    The detector already emits lines top to bottom and left to right; re-sorting them
    breaks rows of digit cells, whose boxes differ by a few pixels vertically.

    A line ending in a hyphen continues the word when the next line starts lowercase:
    Russian typesetting breaks `кото-` / `рый` and keeping the hyphen would index a word
    that does not exist.
    """
    parts: list[str] = []
    for line in lines:
        text = line.text.strip()
        if not text:
            continue
        if parts and parts[-1].endswith("-") and text[0].islower():
            parts[-1] = parts[-1][:-1] + text
        else:
            parts.append(text)
    return "\n".join(parts)


def _line_confidence(lines: Sequence[Line], *, fallback: float) -> float:
    scores = [line.confidence for line in lines if line.text.strip()]
    if not scores:
        return _clamp01(fallback)
    return _clamp01(sum(scores) / len(scores))
