"""Citations: `[chunk_id]` markers in prose, resolved against what the model actually saw.

Evidence is resolved in two places: the hits of this turn and the citations of earlier
turns. A marker that matches neither is dropped - the model cannot cite a chunk it was
never shown, or an id it invented.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Final

from ocrrag_core import (
    SNIPPET_CHARS,
    AnswerPart,
    Citation,
    Hit,
    Turn,
    citation_snippet,
)

CITATION_RE: Final = re.compile(r"\[([^\[\]\s]+)\]")
# Where a sentence ends. A claim is the sentence that carries the marker, not the answer:
# the dock checks one statement against one passage, and a whole answer has no anchor.
SENTENCE_END: Final = re.compile(r"(?<=[.!?…])\s+|\n{2,}")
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
    """
    needle = f"[{marker}]"
    at = text.find(needle)
    if at < 0:
        return None
    start = 0
    end = len(text)
    for match in SENTENCE_END.finditer(text):
        if match.end() <= at:
            start = match.end()
            continue
        if match.start() >= at + len(needle) or match.start() > at:
            end = match.start()
            break
    return strip_citation_markers(text[start:end]).strip() or None


def citation(hit: Hit, claim: str | None = None) -> Citation:
    """A citation of `hit`, quoted around the sentence `claim` that cited it.

    The claim travels with the citation: it is the sentence the reader checks against the
    passage, and this is the only place it is cut with the rules that decided where the
    answer's sentences ended.
    """
    chunk = hit.chunk
    return Citation(
        document_id=chunk.document_id,
        chunk_id=chunk.id,
        page_from=chunk.page_from,
        page_to=chunk.page_to,
        snippet=citation_snippet(chunk.text, claim=claim, limit=SNIPPET_CHARS),
        source=hit.source,
        block_ids=chunk.block_ids,
        claim=(claim or "").strip(),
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
    return tuple(parts)


def _unmark(text: str) -> str:
    """Prose with the markers that resolved to nothing removed, and the spacing repaired.

    A hash the model invented addresses nothing a reader can open, so it does not survive
    into the readable body. Removing it leaves the space that separated it, and a marker at
    the end of a sentence leaves a full stop behind a space — the kind of damage a screen
    used to repair for the server.
    """
    stripped = CITATION_RE.sub("", text)
    stripped = re.sub(r"[ \t]+([.,;:!?»”)\]])(?!\w)", r"\1", stripped)
    return re.sub(r"[ \t]{2,}", " ", stripped)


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

    `text` is the prose the markers came from; each new citation is quoted around the
    sentence that carries its marker, so the fragment the reader checks is the fragment
    the answer leaned on.
    """
    history = history or {}
    result: list[Citation] = []
    used: set[str] = set()
    for chunk_id in markers:
        if chunk_id in used:
            continue
        hit = seen.get(chunk_id)
        if hit is not None:
            claim = citing_sentence(text, chunk_id) if text else None
            result.append(citation(hit, claim))
            used.add(chunk_id)
        elif chunk_id in history:
            result.append(history[chunk_id])
            used.add(chunk_id)
    return result


__all__ = [
    "CITATION_RE",
    "SNIPPET_CHARS",
    "answer_body",
    "citation",
    "citation_markers",
    "citing_sentence",
    "history_citations",
    "resolve_citations",
    "strip_citation_markers",
]
