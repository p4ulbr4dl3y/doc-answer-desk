"""Fragments as the model sees them: one compact block per hit, cut at a boundary.

Every answerer faces the same two problems: a chunk can be three thousand characters of
OCR noise, and the whole window has to be bounded before the request goes out. Both are
formatting, not retrieval - the order and the scores arrive already ranked.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from ocrrag_core import Hit

from .tables import format_tables_for_prompt
from .text import TRUNCATION_MARKER, truncate_chars

EMPTY_RESULT: Final = (
    "Результатов нет. Попробуй более широкий запрос или ответь по уже показанным фрагментам."
)

# The block header is the only structural delimiter the prompt has: a chunk that starts a
# line with a forged header, `document=`, `Вопрос:` or a section label would read as a new
# fragment (with an id the model may then cite) or as a new instruction. Such lines are
# prefixed so they stay visibly inside the fragment body.
_STRUCTURE_LINE: Final = re.compile(
    r"(?mi)^[ \t]*(?="
    r"\[[^\]\n]{1,200}\][ \t]*document[ \t]*="
    r"|document[ \t]*="
    r"|Вопрос[ \t]*:"
    r"|Уже найденные фрагменты[ \t]*:"
    r"|Новых фрагментов[ \t]*:"
    r"|Фрагмент[ \t]*\d+[ \t]*:"
    r"|Ответ предыдущей попытки"
    r"|ОТКАЗ\s*[:：]"
    r")"
)
QUOTED_PREFIX: Final = "(в тексте) "


def escape_structure(text: str) -> str:
    """Prefix lines that try to impersonate the prompt's own markup.

    Only a line *start* is structural: a `[id] document=` inside a sentence is ordinary
    text, while one at column zero would become a second fragment header. The prefix is
    visible to the model, so a forged id is read as quoted document text, not as a header.
    """
    return _STRUCTURE_LINE.sub(QUOTED_PREFIX, text)


def cut_at_boundary(text: str, limit: int) -> str:
    """Truncate at a line or block boundary, so a table row and a heading stay whole."""
    if len(text) <= limit:
        return text
    budget = limit - len(TRUNCATION_MARKER)
    if budget <= 0:
        return text[:limit]
    head = text[:budget]
    floor = max(0, budget // 2)
    cut = max(head.rfind("\n"), head.rfind("</tr>"), head.rfind("</table>"))
    if cut < floor:
        cut = head.rfind(" ", floor)
    if cut < floor:
        cut = budget
    return head[:cut].rstrip() + TRUNCATION_MARKER


def format_hits(
    hits: Sequence[Hit],
    *,
    max_chars: int,
    format_tables: bool = True,
) -> str:
    """One block per hit. Stable order: the facade already ranked them.

    The `[id] document=... pages=...` line opens the block; the blank line before the next
    header closes it. A long chunk is cut at a block boundary and marked `(обрезано)`: the
    model must know that it sees a prefix, not the whole fragment. The body is passed
    through `escape_structure`, so document text cannot forge a header of its own.
    """
    if not hits:
        return EMPTY_RESULT
    blocks = []
    for hit in hits:
        raw = format_tables_for_prompt(hit.chunk.text) if format_tables else hit.chunk.text
        text = escape_structure(cut_at_boundary(raw, max_chars))
        blocks.append(
            f"[{hit.chunk.id}] document={hit.chunk.document_id} "
            f"pages={hit.chunk.page_from}-{hit.chunk.page_to}\n{text}"
        )
    return "\n\n".join(blocks)


def select_hits(
    hits: Sequence[Hit],
    *,
    max_hits: int,
    max_hit_chars: int,
    max_chars: int,
) -> tuple[str, list[Hit]]:
    """Format only the hits that fit; the returned list is exactly what the model saw.

    A chunk counts as seen only if its block reached the prompt, otherwise the model
    could cite an id it never saw and the citation would look grounded.

    Hits arrive already packed for a reader: the core keeps `max_per_document` and puts
    odd ranks at the end ("lost in the middle"). That order is only safe when the whole
    list is shown. Here a clipped window drops the tail, and the second-best chunk - the
    one the packing moved to the end - would silently disappear. So rank by score again
    before clipping; ties keep the incoming order.
    """
    blocks: list[str] = []
    shown: list[Hit] = []
    used = 0
    ranked = sorted(hits, key=lambda hit: hit.score, reverse=True)
    for hit in ranked[:max_hits]:
        block = format_hits([hit], max_chars=max_hit_chars)
        cost = len(block) + (2 if blocks else 0)
        if blocks and used + cost > max_chars:
            break
        blocks.append(block)
        shown.append(hit)
        used += cost
    text = "\n\n".join(blocks)
    if len(text) > max_chars:
        text = truncate_chars(text, max_chars)
    return text, shown


__all__ = [
    "EMPTY_RESULT",
    "QUOTED_PREFIX",
    "TRUNCATION_MARKER",
    "cut_at_boundary",
    "escape_structure",
    "format_hits",
    "select_hits",
]
