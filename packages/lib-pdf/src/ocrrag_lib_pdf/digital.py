"""Digital PDF layout builder: lines, paragraphs, columns, dehyphenation and headers/footers."""

from __future__ import annotations

import re
import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from ocrrag_core import BBox, Block, BlockType, Page, Spec
from ocrrag_lib_layout import reading_order
from pydantic import Field

_LIGATURE_TABLE: Final[dict[int, str]] = str.maketrans(
    {
        "\ufb00": "ff",
        "\ufb01": "fi",
        "\ufb02": "fl",
        "\ufb03": "ffi",
        "\ufb04": "ffl",
        "\ufb05": "st",
        "\ufb06": "st",
        "\u00ad": "",
        "\u00a0": " ",
    }
)
_DEHYPHEN_RE: Final = re.compile(r"([а-яёa-z])-\s*\n\s*([а-яёa-z])", re.IGNORECASE)
_PAGE_NUM_RE: Final = re.compile(
    r"^\s*(?:[-–—]?\s*)?(?:стр\.?|страница|page|p\.)?\s*\d{1,5}"
    r"(?:\s*(?:из|of|/)\s*\d{1,5})?(?:\s*[-–—])?\s*$",
    re.IGNORECASE,
)
_DIGITS_RE: Final = re.compile(r"\d+")
_SECTION_HEADING_RE: Final = re.compile(
    r"^(?:(?:Раздел|Глава|Статья|Приложение|Часть|Section|Chapter)\s+[\dIVXLCDM]+(?:\.\d+)*\.?"
    r"|\d+(?:\.\d+)+\.?)\s+\S+",
    re.IGNORECASE,
)
_LIST_START_RE: Final = re.compile(r"^\s*(?:[-•—*]|\d+[.)]|[а-яa-z]\))\s+\S+", re.IGNORECASE)
_KEEP_OUT_TYPES: Final[frozenset[str]] = frozenset({"header", "footer", "page_number"})
MAX_GARBLED_RATIO: Final[float] = 0.04


@dataclass(frozen=True)
class DigitalSpan:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def height(self) -> float:
        return max(1.0, self.y1 - self.y0)

    @property
    def width(self) -> float:
        return max(1.0, self.x1 - self.x0)


@dataclass(frozen=True)
class DigitalPageInput:
    index: int
    width: int
    height: int
    rects: Sequence[tuple[str, tuple[float, float, float, float]]]


def normalize_pdf_text(text: str) -> str:
    """Expand ligatures, strip soft hyphens and rejoin hyphenated line breaks."""
    cleaned = text.translate(_LIGATURE_TABLE).replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _DEHYPHEN_RE.sub(r"\1\2", cleaned)
    lines = [" ".join(ln.split()) for ln in cleaned.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


class TounicodeDefect(Spec):
    """Bad `/ToUnicode` characters in a text layer: the measured share and the limit it broke.

    The share is evidence, not a verdict, and the text itself never appears here.
    """

    chars: int = Field(ge=1)
    bad_chars: int = Field(ge=0)
    ratio: float = Field(ge=0, le=1)
    max_ratio: float = Field(gt=0, le=1)


def tounicode_defect(text: str, *, max_ratio: float = MAX_GARBLED_RATIO) -> TounicodeDefect | None:
    """Broken `/ToUnicode` / PUA evidence with its measured share, or `None` within the limit."""
    non_ws = [ch for ch in text if not ch.isspace()]
    if not non_ws:
        return None
    bad = sum(
        1
        for ch in non_ws
        if ch == "\ufffd" or ("\ue000" <= ch <= "\uf8ff") or ("\x00" <= ch < "\x20") or ch == "\x7f"
    )
    ratio = bad / len(non_ws)
    if ratio <= max_ratio:
        return None
    return TounicodeDefect(chars=len(non_ws), bad_chars=bad, ratio=ratio, max_ratio=max_ratio)


def is_garbled_tounicode(text: str, *, max_ratio: float = MAX_GARBLED_RATIO) -> bool:
    """Boolean view of `tounicode_defect` for callers that only branch on the verdict."""
    return tounicode_defect(text, max_ratio=max_ratio) is not None


def _clamp_box(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    width: int,
    height: int,
) -> BBox:
    w = float(max(1, width))
    h = float(max(1, height))
    lx0, lx1 = sorted((x0, x1))
    ly0, ly1 = sorted((y0, y1))
    return BBox(
        x0=round(min(max(lx0, 0.0), w), 2),
        y0=round(min(max(ly0, 0.0), h), 2),
        x1=round(min(max(lx1, 0.0), w), 2),
        y1=round(min(max(ly1, 0.0), h), 2),
    )


def _group_rects_into_lines(
    rects: Sequence[tuple[str, tuple[float, float, float, float]]],
) -> list[DigitalSpan]:
    """Merge horizontal word/fragment rects on the same baseline without crossing gutters."""
    spans: list[DigitalSpan] = []
    for raw_txt, (x0, y0, x1, y1) in rects:
        txt = raw_txt.translate(_LIGATURE_TABLE).replace("\r\n", "\n").replace("\r", "\n").strip()
        if not txt:
            continue
        lx0, lx1 = sorted((float(x0), float(x1)))
        ly0, ly1 = sorted((float(y0), float(y1)))
        # If pdfium returned a multi-line rect, split its vertical box evenly per line
        raw_lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        if len(raw_lines) > 1:
            step = max(1.0, (ly1 - ly0) / len(raw_lines))
            for idx, ln in enumerate(raw_lines):
                spans.append(
                    DigitalSpan(
                        text=ln,
                        x0=lx0,
                        y0=ly0 + idx * step,
                        x1=lx1,
                        y1=ly0 + (idx + 1) * step,
                    )
                )
        else:
            spans.append(DigitalSpan(text=raw_lines[0], x0=lx0, y0=ly0, x1=lx1, y1=ly1))

    if not spans:
        return []

    spans.sort(key=lambda s: (round(s.y0, 1), s.x0))
    lines: list[DigitalSpan] = []
    for sp in spans:
        merged = False
        for idx in range(len(lines) - 1, max(-1, len(lines) - 6), -1):
            cur = lines[idx]
            y_overlap = min(cur.y1, sp.y1) - max(cur.y0, sp.y0)
            min_h = min(cur.height, sp.height)
            if y_overlap < 0.45 * min_h:
                continue
            # Ensure rects are ordered left-to-right and gap is narrower than a column gutter
            left, right = (cur, sp) if cur.x0 <= sp.x0 else (sp, cur)
            h_gap = right.x0 - left.x1
            max_word_gap = max(min_h * 2.4, 18.0)
            if -min_h <= h_gap <= max_word_gap:
                sep = "" if left.text.endswith("-") or h_gap < -0.5 else " "
                lines[idx] = DigitalSpan(
                    text=f"{left.text}{sep}{right.text}".strip(),
                    x0=min(left.x0, right.x0),
                    y0=min(left.y0, right.y0),
                    x1=max(left.x1, right.x1),
                    y1=max(left.y1, right.y1),
                )
                merged = True
                break
        if not merged:
            lines.append(sp)
    return lines


def _merge_lines_into_paragraphs(
    lines: list[DigitalSpan],
    page_height: int,
) -> tuple[list[DigitalSpan], float]:
    """Group consecutive lines within the same column into paragraph spans."""
    if not lines:
        return [], 12.0
    median_h = float(statistics.median(ln.height for ln in lines))
    top_band = page_height * 0.11
    bot_band = page_height * 0.89

    # Partition lines by rough column alignment using XY-like ordering first:
    # sort primarily by x-band when lines don't horizontally overlap
    temp_blocks = [
        Block(
            id=f"ln-{i}",
            type="text",
            text=ln.text,
            bbox=BBox(x0=ln.x0, y0=ln.y0, x1=ln.x1, y1=ln.y1),
        )
        for i, ln in enumerate(lines)
    ]
    ordered_temp = reading_order(temp_blocks, gap_ratio=0.02, fallback_gap_ratio=0.008)
    by_id = {f"ln-{i}": ln for i, ln in enumerate(lines)}
    ordered_lines = [by_id[b.id] for b in ordered_temp]

    paragraphs: list[DigitalSpan] = []
    for ln in ordered_lines:
        if not paragraphs:
            paragraphs.append(ln)
            continue
        prev = paragraphs[-1]
        in_margin_prev = prev.y1 <= top_band or prev.y0 >= bot_band
        in_margin_cur = ln.y1 <= top_band or ln.y0 >= bot_band
        v_gap = ln.y0 - prev.y1
        x_overlap = min(prev.x1, ln.x1) - max(prev.x0, ln.x0)
        min_w = min(prev.width, ln.width)
        # Estimate single-line height of prev (prev may already hold multiple lines)
        prev_line_count = max(1, prev.text.count("\n") + 1)
        prev_line_h = prev.height / prev_line_count
        similar_font = abs(ln.height - prev_line_h) <= 0.25 * max(ln.height, prev_line_h)
        starts_new_item = bool(_LIST_START_RE.match(ln.text) or _SECTION_HEADING_RE.match(ln.text))
        prev_is_heading = prev_line_h >= median_h * 1.25 or bool(
            _SECTION_HEADING_RE.match(prev.text)
        )

        if (
            not in_margin_prev
            and not in_margin_cur
            and not starts_new_item
            and not prev_is_heading
            and similar_font
            and -0.4 * median_h <= v_gap <= 0.85 * median_h
            and x_overlap >= 0.35 * min_w
            and abs(ln.x0 - prev.x0) <= 36.0
        ):
            paragraphs[-1] = DigitalSpan(
                text=normalize_pdf_text(f"{prev.text}\n{ln.text}"),
                x0=min(prev.x0, ln.x0),
                y0=min(prev.y0, ln.y0),
                x1=max(prev.x1, ln.x1),
                y1=max(prev.y1, ln.y1),
            )
        else:
            paragraphs.append(
                DigitalSpan(
                    text=normalize_pdf_text(ln.text),
                    x0=ln.x0,
                    y0=ln.y0,
                    x1=ln.x1,
                    y1=ln.y1,
                )
            )
    return paragraphs, median_h


def _running_key(text: str) -> str:
    return _DIGITS_RE.sub("#", " ".join(text.lower().split()))


def build_digital_pages(
    pages_input: Sequence[DigitalPageInput],
    doc_prefix: str,
) -> list[Page]:
    """Build structured, column-ordered `Page` IR with header/footer/title/list types."""
    per_page_spans: list[tuple[DigitalPageInput, list[DigitalSpan], float]] = []
    top_counts: Counter[str] = Counter()
    bot_counts: Counter[str] = Counter()

    for p_in in pages_input:
        lines = _group_rects_into_lines(p_in.rects)
        paras, median_h = _merge_lines_into_paragraphs(lines, p_in.height)
        per_page_spans.append((p_in, paras, median_h))

        seen_top: set[str] = set()
        seen_bot: set[str] = set()
        for sp in paras:
            if len(sp.text) > 140:
                continue
            key = _running_key(sp.text)
            if not key:
                continue
            if p_in.height > 0 and sp.y1 <= p_in.height * 0.12:
                seen_top.add(key)
            elif p_in.height > 0 and sp.y0 >= p_in.height * 0.88:
                seen_bot.add(key)
        for k in seen_top:
            top_counts[k] += 1
        for k in seen_bot:
            bot_counts[k] += 1

    n_pages = len(pages_input)
    repeat_threshold = max(2, (n_pages // 2) + 1) if n_pages >= 2 else 999_999

    out_pages: list[Page] = []
    for p_in, paras, median_h in per_page_spans:
        raw_blocks: list[Block] = []
        for idx, sp in enumerate(paras):
            if not sp.text:
                continue
            in_top = p_in.height > 0 and sp.y1 <= p_in.height * 0.12
            in_bot = p_in.height > 0 and sp.y0 >= p_in.height * 0.88
            key = _running_key(sp.text)
            line_cnt = max(1, sp.text.count("\n") + 1)
            est_line_h = sp.height / line_cnt

            if (in_top or in_bot) and _PAGE_NUM_RE.match(sp.text):
                b_type: BlockType = "page_number"
            elif in_top and len(sp.text) <= 140 and top_counts[key] >= repeat_threshold:
                b_type = "header"
            elif in_bot and len(sp.text) <= 140 and bot_counts[key] >= repeat_threshold:
                b_type = "footer"
            elif (
                line_cnt <= 3
                and len(sp.text) <= 180
                and (
                    est_line_h >= median_h * 1.25 or _SECTION_HEADING_RE.match(sp.text) is not None
                )
            ):
                b_type = "title"
            elif _LIST_START_RE.match(sp.text):
                b_type = "list"
            else:
                b_type = "text"

            raw_blocks.append(
                Block(
                    id=f"{doc_prefix}-p{p_in.index}-t{idx}",
                    type=b_type,
                    text=sp.text,
                    bbox=_clamp_box(sp.x0, sp.y0, sp.x1, sp.y1, p_in.width, p_in.height),
                    confidence=1.0,
                )
            )

        ordered_blocks = reading_order(
            raw_blocks,
            gap_ratio=0.02,
            keep_out=_KEEP_OUT_TYPES,
            fallback_gap_ratio=0.008,
        )
        renumbered = tuple(
            Block(
                id=f"{doc_prefix}-p{p_in.index}-b{b_idx}",
                type=blk.type,
                text=blk.text,
                bbox=blk.bbox,
                confidence=blk.confidence,
                tables=blk.tables,
            )
            for b_idx, blk in enumerate(ordered_blocks)
        )
        out_pages.append(
            Page(
                index=p_in.index,
                width=p_in.width,
                height=p_in.height,
                blocks=renumbered,
                ordered=True,
            )
        )
    return out_pages
