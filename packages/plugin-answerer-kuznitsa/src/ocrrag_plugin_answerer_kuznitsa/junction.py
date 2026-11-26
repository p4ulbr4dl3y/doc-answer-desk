"""Deterministic junction detector for the four-directorate regulation corpus.

The model often answers a question that is genuinely ambiguous across directorates or stages
because the retrieved fragments each look complete on their own. The prompt asks it to
clarify in that case, but a model at `temperature > 0` sometimes commits anyway. This gate
is the cheap, testable backstop: if the retrieved fragments come from several documents and
the question names none of the organizational units, the answer is not decidable - replace
it with a clarifying question that lists the documents actually found.

The unit vocabulary is derived from the `[Документ: …]` breadcrumbs the chunker writes into
every fragment, so a different corpus only needs its own `junction_unit_prefixes`. Prefixes
are compared after normalization because Russian inflects the same name (`Дирекция`,
`Дирекции`, `дирекциях`).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Final

from ocrrag_core import Hit

DEFAULT_UNIT_PREFIXES: Final[tuple[str, ...]] = ("дирекц", "дбрцт")

_TITLE_RE: Final[re.Pattern[str]] = re.compile(r"\[Документ:\s*([^|\]\n]+)")
_MAX_OPTION_CHARS: Final[int] = 120


def _norm(text: str) -> str:
    return text.lower().replace("ё", "е")


def document_title(text: str) -> str:
    """Return the document name from a chunk breadcrumb, or an empty string."""
    match = _TITLE_RE.search(text)
    return " ".join(match.group(1).split()) if match else ""


def named_units(text: str, prefixes: Sequence[str] = DEFAULT_UNIT_PREFIXES) -> frozenset[str]:
    """Which configured organizational units the text explicitly names."""
    words = re.findall(r"[а-яеa-z0-9]+", _norm(text))
    return frozenset(
        prefix for prefix in prefixes if any(word.startswith(prefix) for word in words)
    )


def _titles(hits: Iterable[Hit], limit: int) -> tuple[str, ...]:
    seen: dict[str, str] = {}
    for hit in hits:
        if hit.chunk.document_id in seen:
            continue
        title = document_title(hit.chunk.text)
        if title:
            seen[hit.chunk.document_id] = title
        if len(seen) >= limit:
            break
    return tuple(seen.values())


def clarify_options(
    query: str,
    hits: Sequence[Hit],
    *,
    prefixes: Sequence[str] = DEFAULT_UNIT_PREFIXES,
    limit: int = 8,
) -> tuple[str, ...] | None:
    """Documents to offer as choices when the question is an unresolved junction.

    `None` means "not a junction": either the fragments come from one document, or the
    question already names the unit that separates them.
    """
    titles = _titles(hits, limit)
    if len(titles) < 2 or named_units(query, prefixes):
        return None
    options: list[str] = []
    for title in titles:
        short = title[:_MAX_OPTION_CHARS].strip()
        if short and short not in options:
            options.append(short)
        if len(options) == 4:
            break
    return tuple(options) if len(options) >= 2 else None


def clarify_question(options: Sequence[str]) -> str:
    """One short question that names the choices the fragments actually support."""
    return (
        "Вопрос затрагивает несколько регламентов. Уточните, пожалуйста, о каком "
        f"подразделении или процессе идёт речь: {'; '.join(options)}?"
    )
