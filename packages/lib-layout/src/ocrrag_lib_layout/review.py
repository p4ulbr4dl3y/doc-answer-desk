"""Which pages a reader should check before trusting the machine's reading of them.

A report, not a chunker. It mirrors what the chunker runs — a page is ordered by geometry
only when a band separates it, text of a boilerplate type is dropped — and adds the one case
the chunker cannot see at all: a block with no box. The agreement between this module and
`reading_order` lives in this same package, so the report and the chunker read one
threshold instead of two copies that a test has to keep in step.

The order rule predicts the harm, not the symptom. «No band» is not the doubt: a dense
single column has no band and sorts correctly anyway. The doubt is a page whose fallback
y-sort would actually interleave two columns — half of the pages the first rule flagged were
that false positive, and a report that cries on 55 honest pages is not read.

The thresholds come from an audit of 2 569 real pages: a tenth have no band, and a third of
those are pages with fewer than three lines, where a straight y-sort is not a guess but the
right answer.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from types import MappingProxyType
from typing import Final, Literal

from ocrrag_core import BBox, Page, Spec

Doubt = Literal["empty", "order", "text", "boxes"]

# Worst first: a page with nothing on it is a bigger problem than a missing box.
DOUBT_ORDER: tuple[Doubt, ...] = ("empty", "order", "text", "boxes")

DOUBT_WORD: Final = MappingProxyType(
    {
        "empty": "пусто",
        "order": "порядок",
        "text": "текст",
        "boxes": "рамки",
    }
)

# One sentence per reason, said once. A page carries the word; the list carries the meaning,
# so a reader who lands on page 40 does not have to guess what «порядок» pointed at.
DOUBT_NOTE: Final = MappingProxyType(
    {
        "empty": "ничего не распознано",
        "order": "разрез не нашёлся, строки могут читаться поперёк колонок",
        "text": "шапка или колонтитул несёт смысл и будет выброшен",
        "boxes": "у блока нет координат, страницу нечем разметить",
    }
)

# Same band as `reading_order.DEFAULT_GAP_RATIO`: a page is "cut" when a band is this wide.
GAP_RATIO = 0.02
# A page this sparse cannot be read out of order: there is no order to get wrong.
MIN_BLOCKS = 3
# Two lines of a header are a running head; a paragraph typed as one is a sentence.
LONG_TEXT = 120
# Types the chunker drops by default. Kept in step with `LayoutSettings.drop_types`.
BOILERPLATE = frozenset({"header", "footer", "page_number"})

Rect = tuple[float, float, float, float]


class PageReview(Spec):
    """One page worth a look: the codes, never the words (ADR-0056)."""

    index: int
    reasons: tuple[Doubt, ...]


def is_body(block_text: str, block_type: str) -> bool:
    """A line the chunker actually reads: text that survives `drop_types`.

    A page of running heads is not hard to order, it is empty — counting boilerplate as body
    made the report flag pages whose own text reads «ничего не распознано».
    """
    return bool(block_text.strip()) and block_type not in BOILERPLATE


def _fraction(bbox: BBox | None, page: Page) -> Rect | None:
    if bbox is None or page.width <= 0 or page.height <= 0:
        return None
    return (
        bbox.x0 / page.width,
        bbox.y0 / page.height,
        bbox.x1 / page.width,
        bbox.y1 / page.height,
    )


def widest_band(spans: Iterable[tuple[float, float]]) -> float:
    """The widest gap no box crosses along one axis, as a share of that axis.

    A band is measured between the far edge of everything seen so far and the near edge of
    the next box, which is what makes two columns share a band and a paragraph plus a
    full-width heading not.
    """
    ordered = sorted(spans)
    if len(ordered) < 2:
        return 0.0
    low = min(start for start, _ in ordered)
    high = max(end for _, end in ordered)
    if high <= low:
        return 0.0
    reach = ordered[0][1]
    best = 0.0
    for start, end in ordered[1:]:
        best = max(best, start - reach)
        reach = max(reach, end)
    return best / (high - low)


def finds_a_cut(rects: Sequence[Rect]) -> bool:
    """Whether some band separates the page at all, columns first — as the chunker asks."""
    columns = widest_band((rect[0], rect[2]) for rect in rects)
    if columns >= GAP_RATIO:
        return True
    rows = widest_band((rect[1], rect[3]) for rect in rects)
    return rows >= GAP_RATIO


def mixes_columns(rects: Sequence[Rect]) -> bool:
    """Would a plain y-sort actually mix two columns: boxes sharing height, sharing no width.

    A page without a band is only a doubt when this is true — a single column of dense
    paragraphs has no band either, and sorting it by y is the right answer, not a guess. The
    audit found exactly one page in 2 569 that mixes under the fallback.
    """
    for left, a in enumerate(rects):
        for b in rects[left + 1 :]:
            apart = a[2] <= b[0] or b[2] <= a[0]
            share_height = min(a[3], b[3]) - max(a[1], b[1]) > 0
            if apart and share_height:
                return True
    return False


def page_doubts(page: Page) -> tuple[Doubt, ...]:
    """Why a page is worth a look, worst first.

    Orders are checked first because a misplaced line is the only defect that changes what
    the page says rather than how much of it survives.
    """
    if not page.blocks:
        return ("empty",)

    reasons: set[Doubt] = set()
    # The cut is tested on every placed block, pictures included: a picture spanning the
    # gutter is exactly what makes the chunker fall back to a y-sort and read across columns.
    fractions: dict[str, Rect | None] = {
        block.id: _fraction(block.bbox, page) for block in page.blocks
    }
    placed: list[Rect] = [rect for rect in fractions.values() if rect is not None]
    body = [block for block in page.blocks if is_body(block.text, block.type)]
    # Boilerplate is not body, but a long one is still the case worth reporting: it is text
    # that the chunker will drop.
    boilerplate = [
        block for block in page.blocks if block.type in BOILERPLATE and block.text.strip()
    ]

    if len(placed) < len(page.blocks) and (
        # A page whose blocks never had coordinates is consistent, not broken: a .docx
        # carries no geometry on any block (and no page size either), so there is no
        # markup to be incomplete about, and flagging every such page is the noise this
        # report avoids. The doubt is coordinates that exist but cannot be used: some
        # blocks placed and others not, or boxes with no page size to judge them by.
        placed or any(block.bbox is not None for block in page.blocks)
    ):
        reasons.add("boxes")

    # Narrowing a dict lookup needs the explicit filter: pyright cannot see that the guard and
    # the comprehension test the same key.
    body_rects: list[Rect] = [rect for block in body if (rect := fractions[block.id]) is not None]
    if (
        len(body) >= MIN_BLOCKS
        and len(placed) == len(page.blocks)
        and not finds_a_cut(placed)
        and mixes_columns(body_rects)
    ):
        reasons.add("order")
    if any(len(block.text) > LONG_TEXT for block in boilerplate):
        reasons.add("text")
    return tuple(reason for reason in DOUBT_ORDER if reason in reasons)


def doubts_of(pages: Sequence[Page]) -> tuple[PageReview, ...]:
    """Every page that needs a reader, worst first, in document order within a reason."""
    found = [
        PageReview(index=page.index, reasons=reasons)
        for page in pages
        if (reasons := page_doubts(page))
    ]
    return tuple(
        sorted(found, key=lambda review: (DOUBT_ORDER.index(review.reasons[0]), review.index))
    )


def doubt_words(reasons: Sequence[Doubt]) -> str:
    """The reasons in the order the report uses, as one quiet line: «порядок · текст»."""
    return " · ".join(DOUBT_WORD[reason] for reason in DOUBT_ORDER if reason in reasons)


def doubt_note(reasons: Sequence[Doubt]) -> str:
    """One sentence per reason, for the page a reader lands on."""
    return " · ".join(DOUBT_NOTE[reason] for reason in DOUBT_ORDER if reason in reasons)


__all__ = [
    "BOILERPLATE",
    "DOUBT_NOTE",
    "DOUBT_ORDER",
    "DOUBT_WORD",
    "GAP_RATIO",
    "LONG_TEXT",
    "MIN_BLOCKS",
    "Doubt",
    "PageReview",
    "doubt_note",
    "doubt_words",
    "doubts_of",
    "finds_a_cut",
    "is_body",
    "mixes_columns",
    "page_doubts",
    "widest_band",
]
