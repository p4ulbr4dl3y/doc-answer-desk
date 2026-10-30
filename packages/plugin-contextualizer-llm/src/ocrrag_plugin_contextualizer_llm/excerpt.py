"""The document excerpt a chunk is contextualised against.

A chunk from page 50 must not be explained by the first 20k characters of the document:
the model would be asked to situate text it cannot see and would invent a context. So the
excerpt is a window centred on the chunk, with `…` marking that the document continues.

The window alone is not enough either: a chunk from the middle of an act does not say which
act it is, and the title, number and date live at the head. So the excerpt is the document
head followed by the window around the chunk, `…` in between. `head_chars` is the price of
that identity; the head is skipped when the window already starts inside it.

The chunk text is matched against a whitespace-collapsed copy of the document, because the
chunker re-joins words and OCR line breaks do not survive into `chunk.text`. The collapse
keeps an index map, so the window is cut in the original coordinates.
"""

from __future__ import annotations

from collections.abc import Sequence

from ocrrag_core import Chunk

ELLIPSIS = "…"
PROBE_CHARS = 200


def excerpts(
    document: str,
    chunks: Sequence[Chunk],
    limit: int,
    head_chars: int = 0,
) -> list[str]:
    """One excerpt per chunk: the whole document when it fits, head + window around it otherwise.

    `limit` bounds the window only; the head is extra, so the excerpt may be up to
    `head_chars + limit` characters long.
    """
    if len(document) <= limit:
        return [document] * len(chunks)
    squashed, origin = _squash(document)
    return [_excerpt(document, squashed, origin, chunk.text, limit, head_chars) for chunk in chunks]


def _excerpt(
    document: str,
    squashed: str,
    origin: Sequence[int],
    chunk_text: str,
    limit: int,
    head_chars: int,
) -> str:
    probe = " ".join(chunk_text.split())[:PROBE_CHARS]
    position = squashed.find(probe) if probe else -1
    if position < 0:
        # The chunk does not appear verbatim (OCR rewrite, overlap trimming): show the head
        # and say that the document continues, rather than pretend the head is the whole doc.
        return _clip(document, limit) + ELLIPSIS

    anchor = origin[position]
    margin = max(0, (limit - len(probe)) // 2)
    start = max(0, anchor - margin)
    end = min(len(document), start + limit)
    start = max(0, end - limit)

    parts: list[str] = []
    if start > 0:
        if head_chars > 0 and start > head_chars:
            parts.append(_clip(document[:head_chars], head_chars).strip())
        parts.append(ELLIPSIS)
    parts.append(document[start:end].strip())
    if end < len(document):
        parts.append(ELLIPSIS)
    return "\n".join(parts)


def _squash(text: str) -> tuple[str, list[int]]:
    """Whitespace-collapsed text plus the original index of every character."""
    chars: list[str] = []
    origin: list[int] = []
    pending_space = False
    for index, char in enumerate(text):
        if char.isspace():
            pending_space = True
            continue
        if pending_space and chars:
            chars.append(" ")
            origin.append(index)
        chars.append(char)
        origin.append(index)
        pending_space = False
    return "".join(chars), origin


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rstrip()


__all__ = ["ELLIPSIS", "excerpts"]
