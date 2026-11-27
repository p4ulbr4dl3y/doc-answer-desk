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
# A published Quality Service ruling is an authoritative supplement to the regulation it
# names; second-guessing an answer that rests on it would send the employee back to square
# one, so its presence in the fragments disables the gate.
DEFAULT_EXEMPT_MARKERS: Final[tuple[str, ...]] = ("разъяснен",)

_TITLE_RE: Final[re.Pattern[str]] = re.compile(r"\[Документ:\s*([^|\]\n]+)")
_MAX_OPTION_CHARS: Final[int] = 120
# A definition («Что такое ТКП?», «Что означает РТЗ?») is the same in every regulation that
# uses the term: the fragments span several documents because the term is common, not
# because the answer depends on the directorate. Asking «which unit?» there is noise.
_DEFINITION_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:а\s+)?(?:что\s+(?:такое|означает|значит|подразумевается\s+под)|"
    r"что\s+за\s|как\s+расшифровыва|расшифру|дай(?:те)?\s+определение|"
    r"определение\s|кто\s+такой|кто\s+такая|кто\s+такие)",
    re.IGNORECASE,
)


def is_definition_question(text: str) -> bool:
    """Whether the question asks what a term means rather than how a process runs."""
    return bool(_DEFINITION_RE.match(_norm(text)))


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
    exempt_markers: Sequence[str] = DEFAULT_EXEMPT_MARKERS,
    limit: int = 8,
) -> tuple[str, ...] | None:
    """Documents to offer as choices when the question is an unresolved junction.

    `None` means "not a junction": the fragments come from one document, the question
    already names the unit that separates them, the question asks for a definition, or one
    fragment is a published ruling.
    """
    if is_definition_question(query):
        return None
    titles = _titles(hits, limit)
    if len(titles) < 2 or named_units(query, prefixes):
        return None
    if any(marker in _norm(title) for title in titles for marker in exempt_markers):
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


_STOP_STEMS: Final[frozenset[str]] = frozenset(
    {"кто", "что", "как", "какой", "какая", "каков", "когда", "где", "чем", "это", "для", "при"}
)
_MIN_SHARED_PREFIX: Final[int] = 6
# Words that name a directorate or a business unit. A question that mentions one of them
# cannot be answered from a document that belongs to another.
DEFAULT_FOCUS_UNITS: Final[tuple[str, ...]] = ("тех", "дбрцт", "дирекц", "иб")


def _shares_word(left: str, right: str) -> bool:
    """Russian inflection changes the tail, not the stem: compare a long prefix."""
    size = min(len(left), len(right))
    if size < _MIN_SHARED_PREFIX:
        return left == right
    return left[:_MIN_SHARED_PREFIX] == right[:_MIN_SHARED_PREFIX]


def _words(text: str) -> list[str]:
    return [
        token
        for token in re.findall(r"[а-яёa-z0-9]+", _norm(text))
        if len(token) >= 4 and token not in _STOP_STEMS
    ]


def _units(text: str, prefixes: Sequence[str] = DEFAULT_FOCUS_UNITS) -> frozenset[str]:
    words = re.findall(r"[а-яёa-z0-9]+", _norm(text))
    return frozenset(unit for unit in prefixes if any(word.startswith(unit) for word in words))


def focus_documents(
    query: str,
    hits: Iterable[Hit],
    *,
    prefixes: Sequence[str] = DEFAULT_FOCUS_UNITS,
    limit: int = 12,
) -> frozenset[str] | None:
    """The one document whose *distinctive* title words the question actually names.

    A follow-up like «Проектная деятельность Дирекции ИБ» carries the topic only in the
    dialogue history; retrieval returns chunks from every regulation and the model quotes
    the wrong one. Titles share their unit words (`деятельность`, `дирекции`), so only the
    words unique to one title can pin an answer: a question naming «проектная» belongs to
    the project regulation, while «в технических дирекциях» must not be captured by any
    single title at all. A unit named in the question and absent from a title vetoes that
    title. `None` means no document is singled out.
    """
    titles: dict[str, str] = {}
    for hit in hits:
        if hit.chunk.document_id in titles:
            continue
        title = document_title(hit.chunk.text)
        if title:
            titles[hit.chunk.document_id] = title
        if len(titles) >= limit:
            break
    if len(titles) < 2:
        return None

    query_words = _words(query)
    query_units = _units(query, prefixes)
    # Without a named unit the question is a junction, not a document lookup: narrowing it
    # here would hide the very alternatives the gate must offer. Only a follow-up that
    # names the directorate or stage can pin one document.
    if not query_words or not query_units:
        return None

    # A document of another directorate is not a candidate at all, and only the remaining
    # titles compete for the "distinctive" word: `проектная` is shared with ДБРЦТ's title,
    # yet it separates the two Дирекция ИБ regulations.
    candidates = {
        doc: words
        for doc, words in ((doc, _words(title)) for doc, title in titles.items())
        if query_units <= _units(titles[doc], prefixes)
    }
    if not candidates:
        return None
    if len(candidates) == 1:
        return frozenset(candidates)
    shared = {
        word
        for word in {w for words in candidates.values() for w in words}
        if sum(any(_shares_word(word, other) for other in words) for words in candidates.values())
        > 1
    }

    # A title word is worth as much as it is rare among *all* the titles found: «проекта»
    # names three regulations of four and «пресейл» one, so «пресейл-архитектор ... файл
    # Расчёта проекта в ИБ-пресейле» belongs to the pre-sale regulation, not to a tie that
    # sends the employee a needless «which regulation?».
    all_words = [_words(title) for title in titles.values()]

    def rarity(word: str) -> float:
        return 1.0 / max(1, sum(any(_shares_word(word, w) for w in words) for words in all_words))

    scores: dict[str, float] = {}
    for doc, words in candidates.items():
        distinctive = [
            word
            for word in words
            if word not in shared and any(_shares_word(word, q) for q in query_words)
        ]
        generic = [
            word
            for word in words
            if word in shared and any(_shares_word(word, q) for q in query_words)
        ]
        if distinctive:
            scores[doc] = 2 * sum(rarity(w) for w in distinctive) + 0.5 * sum(
                rarity(w) for w in generic
            )

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    # The named unit already vetoed the other directorates' documents. When no single title
    # wins on its distinctive words, keep the unit's documents together rather than letting
    # an answer about «Дирекция ИБ» quote the Technical directorate's regulation.
    narrowed = frozenset(candidates) if len(candidates) < len(titles) else None
    if not ranked:
        return narrowed
    best_doc, best = ranked[0]
    if len(ranked) > 1 and ranked[1][1] == best:
        return narrowed
    return frozenset({best_doc})
