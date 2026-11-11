"""Recognition-only summaries retained before layout/table aggregation."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Protocol


class ScoredLine(Protocol):
    @property
    def text(self) -> str: ...

    @property
    def confidence(self) -> float: ...


def recognition_score(value: object) -> float:
    """Missing/malformed scores must never become confident recognition evidence."""
    try:
        score = float(str(value))
    except ValueError:
        return 0.0
    return max(0.0, min(1.0, score)) if math.isfinite(score) else 0.0


def confidence_attrs(lines: Sequence[ScoredLine], index: int) -> dict[str, str]:
    """Character-weighted summaries of recognized lines; not calibrated probabilities.

    A missing line cannot contribute. Table-parser text has its own recognition path:
    these scores describe the page-wide recognizer, not the table parser's correctness.
    """
    samples = []
    for line in lines:
        weight = len(line.text.strip())
        if not weight:
            continue
        score = recognition_score(line.confidence)
        samples.append((score, weight, any(c.isdigit() for c in line.text)))
    if not samples:
        return {}
    total = sum(weight for _, weight, _ in samples)
    mean = sum(score * weight for score, weight, _ in samples) / total
    cumulative = 0
    p10 = 0.0
    for score, weight, _ in sorted(samples):
        cumulative += weight
        if cumulative >= total * 0.1:
            p10 = score
            break
    prefix = f"ocr.confidence.page.{index}."
    attrs = {
        prefix + "mean": f"{mean:.6f}",
        prefix + "p10": f"{p10:.6f}",
        prefix + "low_char_fraction": f"{sum(w for s, w, _ in samples if s < 0.5) / total:.6f}",
        prefix + "low_cutoff": "0.5",
        prefix + "lines": str(len(samples)),
    }
    numeric = [score for score, _, has_number in samples if has_number]
    if numeric:
        attrs[prefix + "numeric_min"] = f"{min(numeric):.6f}"
    return attrs
