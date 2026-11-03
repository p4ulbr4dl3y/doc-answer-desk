"""The passage a citation shows: a window around the sentence that cited it.

A citation travels with a piece of text, not with a page: the reader checks one sentence of
the claim against one passage of the source. Chopping the chunk's head at a fixed count was
cheap and wrong twice over - the chunk starts where the previous one ended, so the citing
sentence is often past that count, and the panel then printed "no word matches" against a
prefix that could not contain the words. The window is chosen from the sentence that cited
the chunk, so the quote always contains what it is quoted for.

The cut stays bounded: the answerer's window is what the model saw, this is what the reader
checks, and a citation has to survive a session log, an API response and a scroll box.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

SNIPPET_CHARS: Final = 600
ELLIPSIS: Final = "…"

# A sentence, a table row, a heading: a unit is short enough to be a citation's context and
# long enough that cutting between two of them never splits a word.
_UNIT_RE: Final = re.compile(r"[^.!?…\n]+(?:[.!?…]+|\n|$)")
_WORD_RE: Final = re.compile(r"\w+", re.UNICODE)
# Russian inflects the ends of words, not the starts: four characters are enough to match
# "поставк" in "поставки", "поставку" and "поставками".
STEM = 4
MIN_STEM_WORD = 4


def _stems(text: str) -> set[str]:
    return {
        word[:STEM] if len(word) >= MIN_STEM_WORD else word
        for word in _WORD_RE.findall(text.casefold())
    }


def _units(text: str) -> list[tuple[int, int]]:
    """Sentence-ish spans that carry text; blank lines are not context."""
    spans: list[tuple[int, int]] = []
    for match in _UNIT_RE.finditer(text):
        if match.group().strip():
            spans.append((match.start(), match.end()))
    return spans


def _head(text: str, limit: int) -> str:
    """The first `limit` characters, ending on a sentence if one is near the end."""
    if len(text) <= limit:
        return text.strip()
    head = text[:limit]
    # A sentence end reads as a passage cut; a word end reads as a word cut in half.
    for mark in (". ", "! ", "? ", "… ", "\n"):
        stop = head.rfind(mark)
        if stop >= limit // 2:
            return head[: stop + 1].rstrip() + ELLIPSIS
    stop = head.rfind(" ")
    if stop >= limit // 2:
        head = head[:stop]
    return head.rstrip(" ,;:—-") + ELLIPSIS


def _best_unit(text: str, spans: Sequence[tuple[int, int]], claim: str) -> int | None:
    """The span sharing the most stems with the claim; ties go to the earliest."""
    wanted = _stems(claim)
    if not wanted:
        return None
    best: int | None = None
    best_score = 0
    for index, (start, end) in enumerate(spans):
        score = len(wanted & _stems(text[start:end]))
        if score > best_score:
            best, best_score = index, score
    return best


def citation_snippet(
    text: str,
    *,
    claim: str | None = None,
    limit: int = SNIPPET_CHARS,
) -> str:
    """A bounded window of `text` around the sentence that best matches `claim`.

    Without a claim - the core's auto-citations, where no sentence asked for the chunk -
    the head of the chunk is the window, cut at a word rather than mid-word.
    """
    body = text.strip()
    if not body:
        return ""
    if len(body) <= limit:
        return body

    spans = _units(body)
    anchor = _best_unit(body, spans, claim) if claim else None
    if anchor is None:
        return _head(body, limit)

    first = last = anchor
    # Forward first: the sentence and what follows it is a passage; a window that only
    # reached backwards would show the reader the end of an argument they cannot finish.
    while last + 1 < len(spans) and spans[last + 1][1] - spans[first][0] <= limit:
        last += 1
    while first > 0 and spans[last][1] - spans[first - 1][0] <= limit:
        first -= 1

    if first == anchor and last == anchor and spans[anchor][1] - spans[anchor][0] > limit:
        # One unit larger than the whole budget: a table row, a wall of OCR. Cut inside it.
        piece = _head(body[spans[anchor][0] : spans[anchor][1]], limit)
        return (ELLIPSIS if first > 0 else "") + piece

    quote = body[spans[first][0] : spans[last][1]].strip()
    if first > 0:
        quote = ELLIPSIS + quote
    if last < len(spans) - 1:
        quote = quote + ELLIPSIS
    return quote


__all__ = ["ELLIPSIS", "SNIPPET_CHARS", "citation_snippet"]
