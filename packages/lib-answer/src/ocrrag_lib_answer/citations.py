"""Citations: `[chunk_id]` markers in prose, resolved against what the model actually saw.

Evidence is resolved in two places: the hits of this turn and the citations of earlier
turns. A marker that matches neither is dropped - the model cannot cite a chunk it was
never shown, or an id it invented. Matching is exact: a position in the window (`[3]`, a
form the prompt never prints) and a near-miss hash are both ids nobody can open, so they
resolve to nothing rather than to the nearest chunk.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Final

from ocrrag_core import (
    SNIPPET_CHARS,
    AnswerPart,
    Citation,
    Hit,
    Turn,
    citation_snippet,
    table_row_window,
)

CITATION_RE: Final = re.compile(r"\[([^\[\]\s]+)\]")
# A lenient bracket: anything between brackets, spaces included. A model that writes
# `[id1, id2]` or `[id1; 28.3]` names evidence in one bracket, and the strict regex cannot
# see it at all - the marker is not `[id]`, the prose around it is broken.
MARKER_GROUP_RE: Final = re.compile(r"\[([^\[\]]+)\]")
# Where a sentence ends. A claim is the sentence that carries the marker, not the answer:
# the dock checks one statement against one passage, and a whole answer has no anchor.
SENTENCE_END: Final = re.compile(r"(?<=[.!?…])\s+|\n{2,}")
# Where a sentence or a clause can end. Two of the same mark in a row is never how prose was
# written: it is where a marker stood and was taken out of the sentence.
SENTENCE_MARKS: Final = ".,;:!?…"
FENCE_RE: Final = re.compile(r"```.*?```", re.DOTALL)
MD_LINK_RE: Final = re.compile(r"\[([^\[\]]*)\]\([^)]*\)")


def citation_markers(text: str) -> list[str]:
    """Chunk markers from prose only: code samples and markdown links are not citations."""
    prose = FENCE_RE.sub(" ", text)
    prose = MD_LINK_RE.sub(r"\1", prose)
    return CITATION_RE.findall(prose)


def strip_citation_markers(text: str) -> str:
    """The same masking as `citation_markers`, but the markers come out of the prose.

    A refusal cannot cite: it is the answer that resolves markers into `Citation`s, and a
    structured verdict throws those away. Leaving the raw `[chunk_id]` in the text would
    show the reader an id they cannot open - so the sentences stay and the markers go.
    """
    kept: list[str] = []
    position = 0
    for fence in FENCE_RE.finditer(text):
        kept.append(_strip_prose(text[position : fence.start()]))
        kept.append(fence.group(0))
        position = fence.end()
    kept.append(_strip_prose(text[position:]))
    return "".join(kept)


def _strip_prose(text: str) -> str:
    prose = MD_LINK_RE.sub(r"\1", text)
    prose = CITATION_RE.sub("", prose)
    # Removing a marker that followed a word leaves the space that separated them;
    # a marker at the end of a line leaves a trailing space.
    prose = re.sub(r"[ \t]+([.,;:!?»”)\]])", r"\1", prose)
    prose = re.sub(r"[ \t]+(?=\n|$)", "", prose)
    return re.sub(r"[ \t]{2,}", " ", prose)


def citing_sentence(text: str, marker: str) -> str | None:
    """The sentence that carries `[marker]`, or None when the marker is not in `text`.

    The citation is quoted against the sentence that asked for it: this is the window the
    snippet is cut around, so the reader's highlight has a sentence to land on.

    A lenient marker (`id1, id2`) is found by its bracket, not by an exact needle: the
    model's spacing inside the bracket is not part of the address, and the sentence that
    carries it is still the sentence the question is checked against.
    """
    needle = f"[{marker}]"
    at = text.find(needle)
    width = len(needle)
    if at < 0:
        for match in MARKER_GROUP_RE.finditer(text):
            if " ".join(match.group(1).split()) == marker:
                at = match.start()
                width = match.end() - match.start()
                break
    if at < 0:
        return None
    start = 0
    end = len(text)
    for match in SENTENCE_END.finditer(text):
        if match.end() <= at:
            start = match.end()
            continue
        if match.start() >= at + width or match.start() > at:
            end = match.start()
            break
    sentence = text[start:end]
    # The marker sits inside the sentence window when no sentence break follows it, so it
    # comes out first: a claim is prose, and a multi-token bracket would survive the strict
    # strip that cannot see a space inside brackets.
    if start <= at < end:
        offset = at - start
        sentence = sentence[:offset] + sentence[offset + width :]
    return strip_citation_markers(sentence).strip() or None


def citation(hit: Hit, claim: str | None = None) -> Citation:
    """A citation of `hit`, quoted around the sentence `claim` that cited it.

    The claim travels with the citation: it is the sentence the reader checks against the
    passage, and this is the only place it is cut with the rules that decided where the
    answer's sentences ended.
    """
    chunk = hit.chunk
    # One cut, both fields: the window is already taken from `plain_text`, so `snippet_plain`
    # is that same string. A second pass over the markup would only disagree with it.
    snippet = citation_snippet(chunk.text, claim=claim, limit=SNIPPET_CHARS)
    return Citation(
        document_id=chunk.document_id,
        chunk_id=chunk.id,
        page_from=chunk.page_from,
        page_to=chunk.page_to,
        snippet=snippet,
        snippet_plain=snippet,
        source=hit.source,
        block_ids=chunk.block_ids,
        claim=(claim or "").strip(),
        table_row=table_row_window(chunk.text, window=snippet),
    )


def answer_body(text: str, citations: Sequence[Citation]) -> tuple[AnswerPart, ...]:
    """The answer laid out for a reader: prose, a number, prose.

    A marker that resolved to a citation becomes `kind="citation"` carrying its position in
    `citations`; every other marker — an id the model invented, a hash of a chunk it was
    never shown — disappears. That is why this happens on the server: only the side that
    resolved the markers knows which ones were real, and a screen left to decide printed
    hashes and then repaired the gaps they left.

    Returns `()` for text without markers, which is how a client tells an answer that needs
    no layout from one that has a `body`.
    """
    numbers = {item.chunk_id: index for index, item in enumerate(citations, start=1)}
    parts: list[AnswerPart] = []
    prose: list[str] = []
    position = 0
    for match in CITATION_RE.finditer(text):
        number = numbers.get(match.group(1).strip())
        if number is None:
            continue
        # The prose keeps everything before the marker, marker excluded; parts are appended
        # in one go so two adjacent citations do not produce an empty text part.
        prose.append(text[position : match.start()])
        parts.append(AnswerPart(kind="text", text="".join(prose)))
        parts.append(AnswerPart(kind="citation", number=number))
        prose = []
        position = match.end()
    prose.append(text[position:])
    if not parts:
        return ()
    parts.append(AnswerPart(kind="text", text=_unmark("".join(prose))))
    return _seam_drawn(parts)


def _seam_drawn(parts: list[AnswerPart]) -> tuple[AnswerPart, ...]:
    """Prose on the two sides of a marker that stays between them.

    The model writes the sentence end on both sides of a marker — «…Компании. [a1].» —
    and the split keeps both copies: the prose before the citation ends with a full stop
    and the prose after it starts with one. A sentence ends once, so where the mark is
    repeated across a drawn citation the right-hand copy goes. A lone repeated mark (the
    trailing «.» with nothing behind it) disappears together with its part: it is the
    stray dot the reader otherwise meets on its own line.
    """
    out: list[AnswerPart] = []
    for part in parts:
        if (
            part.kind == "text"
            and out
            and out[-1].kind == "citation"
            and len(out) >= 2
            and out[-2].kind == "text"
        ):
            left = out[-2].text
            tail = left.rstrip(" \t")
            mark = tail[-1:] if tail else ""
            if mark and mark in SENTENCE_MARKS and part.text.startswith(mark):
                rest = part.text[1:]
                if not rest.strip():
                    continue
                out.append(AnswerPart(kind="text", text=rest))
                continue
        out.append(part)
    return tuple(out)


def _unmark(text: str) -> str:
    """Prose with the markers that resolved to nothing removed, and the spacing repaired.

    A hash the model invented addresses nothing a reader can open, so it does not survive
    into the readable body. Removing it leaves the space that separated it, and a marker at
    the end of a sentence leaves a full stop behind a space — the kind of damage a screen
    used to repair for the server.
    """
    stripped = _without_markers(_segments(text, lambda _marker: None))
    stripped = re.sub(r"[ \t]+([.,;:!?»”)\]])(?!\w)", r"\1", stripped)
    return re.sub(r"[ \t]{2,}", " ", stripped)


def _segments(text: str, keep: Callable[[str], str | None]) -> list[str | None]:
    """`text` cut at every marker: prose, then what became of the marker, then prose.

    `None` is a marker that names nothing a reader can open: it is removed, and the prose on
    its two sides ends up touching.
    """
    out: list[str | None] = []
    position = 0
    for match in CITATION_RE.finditer(text):
        out.append(text[position : match.start()])
        position = match.end()
        out.append(keep(match.group(1).strip()))
    out.append(text[position:])
    return out


def _without_markers(segments: Sequence[str | None]) -> str:
    """Segments joined back into prose, with the hole a removed marker left closed.

    Taking a marker out puts its two neighbours in each other's place. Where the sentence
    ended on both sides of it, the full stop written after the marker landed on top of the
    one before it and the reader got «г..» instead of «г.». A sentence ends once: where a
    mark is repeated across the hole, the right-hand copy goes with the marker.
    """
    out = ""
    hole = False
    for segment in segments:
        if segment is None:
            hole = True
            continue
        if not segment:
            continue
        out = _seam(out, segment) if hole else out + segment
        hole = False
    return out


def _seam(left: str, right: str) -> str:
    """Prose on the two sides of a marker that is no longer between them."""
    tail = left.rstrip(" \t")
    mark = tail[-1:]
    if mark and mark in SENTENCE_MARKS and right.startswith(mark):
        return tail + right[1:]
    return left + right


def history_citations(history: Sequence[Turn]) -> dict[str, Citation]:
    """Earlier evidence by chunk id, first occurrence wins."""
    citations: dict[str, Citation] = {}
    for turn in history:
        for item in turn.citations:
            citations.setdefault(item.chunk_id, item)
    return citations


def resolve_citations(
    markers: Sequence[str],
    seen: Mapping[str, Hit],
    history: Mapping[str, Citation] | None = None,
    text: str | None = None,
) -> list[Citation]:
    """Markers in prose order, deduplicated, only for chunks the model saw.

    A marker is a chunk id or it is nothing. `[3]`, `[c3]` and a sixteen-hex string one
    character off are ids the model invented: the position of a hit in the window is not an
    id the reader can open, and a near-miss is not evidence. Both used to resolve into a
    citation of a chunk the model never named, so a wrong answer still looked grounded.

    `text` is the prose the markers came from; each new citation is quoted around the
    sentence that carries its marker, so the fragment the reader checks is the fragment
    the answer leaned on.
    """
    history = history or {}
    result: list[Citation] = []
    used: set[str] = set()

    for marker in markers:
        hit = seen.get(marker)
        if hit is not None:
            if marker in used:
                continue
            claim = citing_sentence(text, marker) if text else None
            result.append(citation(hit, claim))
            used.add(marker)
        elif marker in history:
            if marker in used:
                continue
            result.append(history[marker])
            used.add(marker)
    return result


_DANGLING_CHUNK_RE: Final = re.compile(r"^(?:[0-9a-fA-F]{16}|[cC]\d+)$")
_MD_OR_CITATION_RE: Final = re.compile(r"(\[[^\[\]]*\]\([^)]*\))|\[([^\[\]\s]+)\]")


def normalize_citations_in_text(
    text: str,
    citations: Sequence[Citation],
) -> str:
    """Strip chunk markers that resolved to nothing; keep every resolved id as written.

    A marker is never rewritten into another id: `resolve_citations` only ever accepts an
    exact match, so a citation's `chunk_id` is the token that produced it and there is
    nothing to substitute. What is left to do is remove the tokens that are shaped like a
    chunk id - sixteen hex characters, `c1`..`cN` - and point at nothing a reader can
    open. Tokens that only look like brackets (`[2024]`, `a[i]`) are not markers and stay.
    """
    valid_ids = {c.chunk_id for c in citations}

    def _replace_token(match: re.Match[str]) -> str | None:
        if match.group(1):
            return match.group(1)
        marker = match.group(2) or ""
        if marker in valid_ids:
            return f"[{marker}]"
        if _DANGLING_CHUNK_RE.match(marker):
            return None
        return match.group(0)

    def _clean_prose(prose: str) -> str:
        # The tokens go back into one string the way `_unmark` does it: a marker that named
        # nothing leaves its two neighbours touching, and a full stop written on both sides
        # of it is one full stop, not two.
        segments: list[str | None] = []
        position = 0
        for match in _MD_OR_CITATION_RE.finditer(prose):
            segments.append(prose[position : match.start()])
            position = match.end()
            segments.append(_replace_token(match))
        segments.append(prose[position:])
        prose = _without_markers(segments)
        prose = re.sub(r"[ \t]+([.,;:!?»”)\]])", r"\1", prose)
        prose = re.sub(r"[ \t]+(?=\n|$)", "", prose)
        return re.sub(r"[ \t]{2,}", " ", prose)

    kept: list[str] = []
    position = 0
    for fence in FENCE_RE.finditer(text):
        kept.append(_clean_prose(text[position : fence.start()]))
        kept.append(fence.group(0))
        position = fence.end()
    kept.append(_clean_prose(text[position:]))
    return "".join(kept).strip()


__all__ = [
    "CITATION_RE",
    "SNIPPET_CHARS",
    "answer_body",
    "citation",
    "citation_markers",
    "citing_sentence",
    "history_citations",
    "normalize_citations_in_text",
    "resolve_citations",
    "strip_citation_markers",
]
