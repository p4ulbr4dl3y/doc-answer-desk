"""Unit representations, tail overlap, and short chunk merging."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import PurePosixPath

from ocrrag_core.types import Document

from ._counter import _Counter
from ._tables import _split_markup, _split_table
from ._text import _normalised, _split_text


@dataclass(frozen=True, slots=True)
class _Unit:
    """One surviving block, ready for packing. `part` marks a piece of a split block."""

    page: int
    block_id: str
    text: str
    tokens: int
    kind: str
    part: int = 0
    parts: int = 1
    deduped_rows: int = 0
    standalone: bool = False
    section: str = ""

    @property
    def is_table(self) -> bool:
        return self.kind == "table"


def _tail(units: Sequence[_Unit], overlap: int) -> tuple[list[_Unit], int]:
    """Trailing whole blocks that fit into `overlap` tokens, plus the count of short boundaries.

    Only whole blocks are carried, and a table or an already-split block is never cut for the
    sake of overlap, so the seed can be shorter than `overlap`. The second element is `1` when a
    trailing block was left out, `0` when the whole overlap was carried; the caller sums it into
    a per-document counter, so a partial overlap is reported instead of happening silently.
    """
    if overlap <= 0:
        return [], 0
    tail: list[_Unit] = []
    total = 0
    for unit in reversed(units):
        if unit.is_table or unit.parts > 1 or total + unit.tokens > overlap:
            tail.reverse()
            return tail, 1
        tail.append(unit)
        total += unit.tokens
    tail.reverse()
    return tail, 0


def _merge_short_groups(
    groups: list[list[_Unit]],
    min_tokens: int,
    max_tokens: int,
    counter: _Counter,
    max_chars: int = 0,
) -> list[list[_Unit]]:
    """Merge short chunks (< min_tokens) into adjacent chunks when budget holds."""
    if min_tokens <= 0 or len(groups) < 2:
        return groups

    def _is_keep_single(group: Sequence[_Unit]) -> bool:
        return any(u.is_table or u.parts > 1 for u in group)

    def _can_merge(target: list[_Unit], source: list[_Unit]) -> bool:
        if _is_keep_single(target):
            return False
        seen = {(u.block_id, u.part) for u in target}
        fresh = [u for u in source if (u.block_id, u.part) not in seen]
        combined = [*target, *fresh]
        joined = "\n".join(u.text for u in combined)
        if max_chars > 0 and len(joined) > max_chars:
            return False
        return counter.count(joined) <= max_tokens

    i = 0
    while i < len(groups):
        group = groups[i]
        total_tokens = sum(u.tokens for u in group)
        if total_tokens >= min_tokens or _is_keep_single(group):
            i += 1
            continue

        can_prev = i > 0 and _can_merge(groups[i - 1], group)
        can_next = i < len(groups) - 1 and _can_merge(groups[i + 1], group)

        if not can_prev and not can_next:
            i += 1
            continue

        prev_same_page = can_prev and groups[i - 1][-1].page == group[0].page
        next_same_page = can_next and groups[i + 1][0].page == group[-1].page

        if prev_same_page and not next_same_page:
            target_idx = i - 1
        elif next_same_page and not prev_same_page:
            target_idx = i + 1
        elif can_prev:
            target_idx = i - 1
        else:
            target_idx = i + 1

        target = groups[target_idx]
        seen = {(u.block_id, u.part) for u in target}
        fresh = [u for u in group if (u.block_id, u.part) not in seen]
        if target_idx < i:
            target.extend(fresh)
        else:
            groups[target_idx] = fresh + target
        groups.pop(i)
        if target_idx < i:
            i = max(0, i - 1)

    return groups


def _merge_short_tail(
    groups: list[list[_Unit]],
    min_tokens: int,
    max_tokens: int,
    counter: _Counter,
    max_chars: int = 0,
) -> list[list[_Unit]]:
    """Backwards-compatible wrapper around _merge_short_groups."""
    return _merge_short_groups(groups, min_tokens, max_tokens, counter, max_chars)


def _page_counts(doc: Document, blocked: set[str]) -> dict[str, int]:
    """On how many pages each boilerplate text appears: the evidence for `drop_once_only`."""
    seen: dict[str, set[int]] = {}
    for page in doc.pages:
        for block in page.blocks:
            if block.type in blocked:
                text = _normalised(block.text)
                if text:
                    seen.setdefault(text, set()).add(page.index)
    return {text: len(pages) for text, pages in seen.items()}


def _split_unit(
    unit: _Unit,
    budget: int,
    counter: _Counter,
    chars_per_token: float | None,
    max_chars: int = 0,
    *,
    one_row: bool = False,
) -> list[_Unit]:
    """Parts of an over-budget block, or the unit itself when nothing had to be cut."""
    parts: list[str] = []
    if unit.is_table:
        structural = _split_table(
            unit.text,
            budget,
            counter,
            chars_per_token,
            max_chars=max_chars,
            one_row=one_row,
        )
        if structural and (one_row or len(structural) > 1):
            parts = structural
    if not parts and "<" in unit.text:
        markup = _split_markup(unit.text, budget, counter, chars_per_token, max_chars=max_chars)
        if len(markup) > 1:
            parts = markup
    if not parts:
        split = _split_text(unit.text, budget, counter, chars_per_token, max_chars=max_chars)
        if len(split) > 1:
            parts = split
    if not parts:
        return [unit]
    return [
        replace(
            unit,
            text=part,
            tokens=counter.count(part),
            part=index + 1,
            parts=len(parts),
            standalone=one_row,
        )
        for index, part in enumerate(parts)
    ]


def _doc_context_title(doc: Document) -> str:
    src = (doc.source_name or doc.source or "").strip()
    stem = ""
    if src and not src.startswith(("upload:", "http://", "https://")):
        stem = " ".join(PurePosixPath(src.replace("\\", "/")).stem.split())
    title = " ".join((doc.title or "").split())
    if title:
        # A first heading is often the generic half of the file name: «Организация проектной
        # деятельности» in «Организация проектной деятельности Тех дирекции.docx». The
        # breadcrumb is what tells a reader (and the answerer's unit gates) which
        # directorate a fragment belongs to, so the longer name that extends the heading wins.
        if stem and len(stem) > len(title) and stem.lower().startswith(title.lower()):
            return stem
        return title
    return stem


def _apply_context_prefix(
    body: str,
    group: Sequence[_Unit],
    *,
    doc_title: str,
    counter: _Counter,
    max_tokens: int,
    max_chars: int,
    attrs: dict[str, str],
) -> str:
    section = next((u.section for u in group if u.section), "")
    if doc_title:
        attrs["doc_title"] = doc_title
    if section:
        attrs["section"] = section
    parts = [
        p
        for p in (
            f"Документ: {doc_title}" if doc_title else "",
            f"Раздел: {section}" if section else "",
        )
        if p
    ]
    if not parts:
        return body
    candidate = f"[{' | '.join(parts)}]\n{body}"
    if (max_tokens <= 0 or counter.count(candidate) <= max_tokens) and (
        max_chars <= 0 or len(candidate) <= max_chars
    ):
        return candidate
    return body


__all__ = [
    "_Unit",
    "_apply_context_prefix",
    "_doc_context_title",
    "_merge_short_groups",
    "_merge_short_tail",
    "_page_counts",
    "_split_unit",
    "_tail",
]
