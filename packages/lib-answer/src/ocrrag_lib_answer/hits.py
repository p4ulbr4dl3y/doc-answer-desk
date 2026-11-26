"""Fragments as the model sees them: one compact block per hit, cut at a boundary.

Every answerer faces the same two problems: a chunk can be three thousand characters of
OCR noise, and the whole window has to be bounded before the request goes out. Both are
formatting, not retrieval - the order and the scores arrive already ranked.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from ocrrag_core import Hit, Spec
from pydantic import Field

from .tables import format_tables_for_prompt
from .text import TRUNCATION_MARKER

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
# How blocks are glued together. A constant, because the window budget is spent with it.
BLOCK_SEPARATOR: Final = "\n\n"
# A block cut down to its own header would hand the model an id with no evidence behind it,
# and the citation would look grounded. Below this much body the block is dropped instead.
MIN_BODY_CHARS: Final = 80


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


def _body_of(block: str) -> str:
    """The evidence part of a block: everything below the `[id] document=... pages=...` line."""
    return block.partition("\n")[2].removesuffix(TRUNCATION_MARKER)


def _sanitize_source(source: str) -> str:
    """Render `hit.source` onto a single safe header token without structural characters."""
    cleaned = " ".join(source.replace("\r", " ").replace("\n", " ").split())
    return cleaned.replace("[", "(").replace("]", ")")[:200]


def _format_hit(hit: Hit, *, max_chars: int, format_tables: bool) -> tuple[str, bool]:
    """One block, and whether its body was cut to fit `max_chars`.

    The flag is read from the cut itself, not from the rendered text: `cut_at_boundary`
    leaves a marker in the body, but a fragment that carries the marker by itself must not
    be counted as truncated.
    """
    raw = format_tables_for_prompt(hit.chunk.text) if format_tables else hit.chunk.text
    cut = cut_at_boundary(raw, max_chars)
    body = escape_structure(cut)
    safe_src = _sanitize_source(hit.source) if hit.source else ""
    src_part = f" source={safe_src}" if safe_src else ""
    block = (
        f"[{hit.chunk.id}] document={hit.chunk.document_id} "
        f"pages={hit.chunk.page_from}-{hit.chunk.page_to}{src_part}\n{body}"
    )
    return block, cut != raw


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

    This renders blocks and says nothing about what they cost; a caller handing over a
    whole window wants `select_hits`, which reports the loss.
    """
    if not hits:
        return EMPTY_RESULT
    return BLOCK_SEPARATOR.join(
        _format_hit(hit, max_chars=max_chars, format_tables=format_tables)[0] for hit in hits
    )


class HitSelection(Spec):
    """What reached the prompt, and every count of what did not.

    `text` is the fragment window and `hits` are exactly the hits that produced it, in
    prompt order. The counters are the report: `dropped` hits never made it into the
    window, `truncated_hits` were cut to `max_hit_chars`, and `truncated_text` says the
    assembled window itself had to be cut. A caller that reads these numbers cannot
    silently pretend the model read a fragment it never saw.
    """

    text: str
    hits: tuple[Hit, ...] = ()
    dropped: int = Field(default=0, ge=0)
    truncated_hits: int = Field(default=0, ge=0)
    truncated_text: bool = False

    @property
    def shown(self) -> int:
        """How many blocks the model saw: `hits` is that list, so nothing is recounted."""
        return len(self.hits)


def select_hits(
    hits: Sequence[Hit],
    *,
    max_hits: int,
    max_hit_chars: int,
    max_chars: int,
) -> HitSelection:
    """Format the hits that fit and report the ones that did not.

    A chunk counts as seen only if its block reached the prompt, otherwise the model could
    cite an id it never saw and the citation would look grounded. The budget is bounded
    twice - per hit and for the window - and both cuts are reported instead of absorbed: a
    window that quietly loses its tail is a model answering over evidence nobody can check.

    Hits arrive already packed for a reader: the core keeps `max_per_document` and puts
    odd ranks at the end ("lost in the middle"). That order is only safe when the whole
    list is shown. Here a clipped window drops the tail, and the second-best chunk - the
    one the packing moved to the end - would silently disappear. So rank by score again
    before clipping; ties keep the incoming order.

    Both cuts land on a boundary now. A block that does not fit the remaining window is
    cut with `cut_at_boundary` - never appended whole and then sliced mid-row by a hard
    character cut - and such a block counts in `truncated_hits`, because its evidence is
    partial too. `truncated_text` says the window itself, not `max_hit_chars`, is what cut.
    A block that would keep only its header is dropped: the model must not see an id whose
    fragment it never read.
    """
    if not hits:
        return HitSelection(text=EMPTY_RESULT)
    blocks: list[str] = []
    shown: list[Hit] = []
    truncated = 0
    window_cut = False
    used = 0
    ranked = sorted(hits, key=lambda hit: hit.score, reverse=True)
    for hit in ranked[:max_hits]:
        separator = len(BLOCK_SEPARATOR) if blocks else 0
        room = max_chars - used - separator
        block, cut = _format_hit(hit, max_chars=max_hit_chars, format_tables=True)
        if len(block) > room:
            # The window, not the per-hit cap, is what limits this block: cut it at a line
            # boundary and say so, instead of appending it whole and slicing the assembled
            # text mid-row afterwards.
            block = cut_at_boundary(block, room)
            cut = True
            window_cut = True
        if cut and len(_body_of(block)) < MIN_BODY_CHARS:
            # A cut block that keeps only its header hands the model an id with no evidence
            # behind it. A fragment that is short by nature is not cut and passes.
            break
        blocks.append(block)
        shown.append(hit)
        truncated += int(cut)
        used += len(block) + separator
    return HitSelection(
        text=BLOCK_SEPARATOR.join(blocks),
        hits=tuple(shown),
        dropped=len(hits) - len(shown),
        truncated_hits=truncated,
        truncated_text=window_cut,
    )


def selection_attrs(selection: HitSelection) -> dict[str, str]:
    """The report as `Answer.attrs` strings, so every answerer names the loss the same way."""
    return {
        "hits_shown": str(selection.shown),
        "hits_dropped": str(selection.dropped),
        "hits_truncated": str(selection.truncated_hits),
        "hits_text_truncated": "true" if selection.truncated_text else "false",
    }


__all__ = [
    "BLOCK_SEPARATOR",
    "EMPTY_RESULT",
    "MIN_BODY_CHARS",
    "QUOTED_PREFIX",
    "TRUNCATION_MARKER",
    "HitSelection",
    "cut_at_boundary",
    "escape_structure",
    "format_hits",
    "select_hits",
    "selection_attrs",
]
