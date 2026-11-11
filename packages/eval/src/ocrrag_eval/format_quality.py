"""Reference-based format quality metrics; unannotated metrics are never scored as perfect."""

from __future__ import annotations

import html
import unicodedata
from collections import Counter
from collections.abc import Sequence
from html.parser import HTMLParser
from typing import Any

from ocrrag_core import BBox, ConfigError, Document, Page


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


class _TableTextExtractor(HTMLParser):
    """Flatten HTML table markup but retain text outside table boundaries verbatim."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []
        self.depth = 0
        self.saw_table = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self.saw_table = True
            self.depth += 1
        elif self.depth:
            if tag in {"td", "th", "tr", "br"}:
                self.parts.append(" ")
        else:
            self.parts.append(self.get_starttag_text() or "")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.depth:
            if tag == "br":
                self.parts.append(" ")
        else:
            self.parts.append(self.get_starttag_text() or "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self.depth:
            self.depth -= 1
            self.parts.append(" ")
        elif self.depth:
            if tag in {"td", "th", "tr"}:
                self.parts.append(" ")
        else:
            self.parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_entityref(self, name: str) -> None:
        value = f"&{name};"
        self.parts.append(html.unescape(value) if self.depth else value)

    def handle_charref(self, name: str) -> None:
        value = f"&#{name};"
        self.parts.append(html.unescape(value) if self.depth else value)

    def handle_comment(self, data: str) -> None:
        if not self.depth:
            self.parts.append(f"<!--{data}-->")


def _page_text_for_error_rate(page: Page) -> str:
    """Score visible text, not table markup; do not discard malformed/unstructured output."""
    parts: list[str] = []
    for block in page.blocks:
        text = block.text
        if block.tables and "<table" in text.lower():
            parser = _TableTextExtractor()
            parser.feed(text)
            parser.close()
            if parser.saw_table and parser.depth == 0:
                text = "".join(parser.parts)
        if text:
            parts.append(text)
    return "\n".join(parts)


def _distance(ref: Sequence[Any], pred: Sequence[Any]) -> int:
    # Levenshtein distance, linear memory; insertions may make an error rate > 1.
    previous = list(range(len(pred) + 1))
    for i, a in enumerate(ref, 1):
        current = [i]
        for j, b in enumerate(pred, 1):
            current.append(min(current[-1] + 1, previous[j] + 1, previous[j - 1] + (a != b)))
        previous = current
    return previous[-1]


def error_rate(reference: str, prediction: str, *, words: bool = False) -> float:
    ref, pred = _normalize(reference), _normalize(prediction)
    a: Sequence[Any] = ref.split() if words else ref
    b: Sequence[Any] = pred.split() if words else pred
    return _distance(a, b) / len(a) if a else float(bool(b))


def cell_f1(reference: list[list[list[str]]], page: Page) -> float:
    """Exact, whitespace-normalised cells with table, row and column positions.

    Merged cells use their starting column. Duplicate values are counted separately.
    """
    expected = Counter(
        (t, r, c, _normalize(value))
        for t, table in enumerate(reference)
        for r, row in enumerate(table)
        for c, value in enumerate(row)
        if _normalize(value)
    )
    actual: Counter[tuple[int, int, int, str]] = Counter()
    for ti, table in enumerate(t for block in page.blocks for t in block.tables):
        occupied: set[tuple[int, int]] = set()
        for ri, row in enumerate(table.rows):
            ci = 0
            for cell in row.cells:
                while (ri, ci) in occupied:
                    ci += 1
                if _normalize(cell.text):
                    actual[(ti, ri, ci, _normalize(cell.text))] += 1
                for r in range(ri, ri + cell.rowspan):
                    for c in range(ci, ci + cell.colspan):
                        occupied.add((r, c))
                ci += cell.colspan
    correct = sum((expected & actual).values())
    total = sum(expected.values()) + sum(actual.values())
    return 2 * correct / total if total else 1.0


def bbox_iou(a: BBox, b: BBox) -> float:
    intersection = max(0.0, min(a.x1, b.x1) - max(a.x0, b.x0)) * max(
        0.0, min(a.y1, b.y1) - max(a.y0, b.y0)
    )
    area_a = max(0.0, a.width) * max(0.0, a.height)
    area_b = max(0.0, b.width) * max(0.0, b.height)
    union = area_a + area_b - intersection
    return intersection / union if union else 0.0


def page_bbox_iou(reference: list[list[float]], page: Page) -> float:
    """Greedy one-to-one spatial matching, unmatched reference/prediction boxes score zero.

    Reference boxes are normalised to [0,1]; output boxes use page pixel coordinates.
    """
    if page.width <= 0 or page.height <= 0:
        return 0.0
    expected = [BBox(x0=b[0], y0=b[1], x1=b[2], y1=b[3]) for b in reference]
    actual = [
        BBox(
            x0=b.bbox.x0 / page.width,
            y0=b.bbox.y0 / page.height,
            x1=b.bbox.x1 / page.width,
            y1=b.bbox.y1 / page.height,
        )
        for b in page.blocks
        if b.bbox is not None
    ]
    pairs = sorted(
        ((bbox_iou(a, b), i, j) for i, a in enumerate(expected) for j, b in enumerate(actual)),
        reverse=True,
    )
    used_a: set[int] = set()
    used_b: set[int] = set()
    total = 0.0
    for score, i, j in pairs:
        if i not in used_a and j not in used_b:
            used_a.add(i)
            used_b.add(j)
            total += score
    count = max(len(expected), len(page.blocks))
    return total / count if count else 1.0


def score_quality(doc: Document, references: list[dict[str, Any]]) -> dict[str, Any]:
    """Score annotated pages, counting missing/extra pages, and expose sample counts."""
    pages = {p.index: p for p in doc.pages}
    if len(pages) != len(doc.pages):
        raise ConfigError("duplicate page indices in OCR prediction")
    scores: dict[str, list[float]] = {
        "cer": [],
        "wer": [],
        "cell_f1": [],
        "bbox_iou": [],
        "block_type_f1": [],
    }
    for index, ref in enumerate(references):
        page = pages.get(index, Page(index=index))
        if "text" in ref:
            scores["cer"].append(error_rate(ref["text"], _page_text_for_error_rate(page)))
            scores["wer"].append(
                error_rate(ref["text"], _page_text_for_error_rate(page), words=True)
            )
        if "types" in ref:
            expected = Counter(ref["types"])
            predicted = Counter(block.type for block in page.blocks)
            total = sum(expected.values()) + sum(predicted.values())
            scores["block_type_f1"].append(
                2 * sum((expected & predicted).values()) / total if total else 1.0
            )
        if "tables" in ref:
            scores["cell_f1"].append(cell_f1(ref["tables"], page))
        if "boxes" in ref:
            scores["bbox_iou"].append(page_bbox_iou(ref["boxes"], page))
    for index, page in pages.items():
        if index >= len(references) and _page_text_for_error_rate(page).strip():
            text = _page_text_for_error_rate(page)
            scores["cer"].append(error_rate("", text))
            scores["wer"].append(error_rate("", text, words=True))
    return {
        name: {"mean": sum(values) / len(values) if values else None, "pages": len(values)}
        for name, values in scores.items()
    }
