"""A substitution rule told backwards: «X отвечает, при его отсутствии - Y» read as Y, then X.

The live run answered «За планирование поставок отвечает АМ, при его отсутствии - Менеджер
по поставке» from a regulation that says the opposite (п. 7.2.1). The citation was right,
the figures were right, every word was in the fragment - only the two roles had changed
places, and nothing downstream could see it: the number check looks for invented figures,
and the eval looked for the word «АМ». In a corpus of «кто отвечает» rules this is the
error that turns a grounded answer into a false one.

The check is deterministic. It pairs each answer sentence that states a substitution with
the fragment sentence it paraphrases (the one that shares most of its words and states a
substitution too), splits both at the substitution marker, and calls it an inversion when
the answer's substitute is the fragment's principal while the fragment's substitute stands
on the answer's principal side. Nothing else is judged: a sentence without a substitution
marker, or with no fragment sentence close enough to be its source, passes untouched.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from ocrrag_lib_answer import strip_citation_markers

# «при его отсутствии», «в её отсутствие», «в случае отсутствия», «вместо», «за исключением».
_MARKER: Final = re.compile(
    r"\b(?:при\s+(?:его|её|ее|их)\s+отсутствии|в\s+(?:его|её|ее|их\s+)?отсутствие|"
    r"в\s+случае\s+(?:его\s+|её\s+|ее\s+|их\s+)?отсутствия|за\s+исключением|вместо)\b",
    re.IGNORECASE,
)
_SENTENCE: Final = re.compile(r"(?<=[.!?;])\s+|\n+")
_WORD: Final = re.compile(r"[0-9a-zа-яё]+", re.IGNORECASE)
_BREADCRUMB: Final = re.compile(r"^\s*\[[^\]\n]*\]\s*$", re.MULTILINE)
_STEM: Final = 5
# A fragment sentence is the answer's source only when it carries most of the answer's words.
_MIN_SHARED: Final = 0.5


@dataclass(frozen=True, slots=True)
class Inversion:
    """An answer sentence whose roles are swapped against the fragment sentence it restates."""

    answer_sentence: str
    source_sentence: str


def _stems(text: str) -> set[str]:
    words = (w.lower().replace("ё", "е") for w in _WORD.findall(text))
    return {w[:_STEM] for w in words if len(w) >= 2}


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.split(text) if s.strip()]


def _halves(sentence: str) -> tuple[set[str], set[str]] | None:
    match = _MARKER.search(sentence)
    if match is None:
        return None
    left, right = sentence[: match.start()], sentence[match.end() :]
    return _stems(left), _stems(right)


def _source_for(sentence: str, evidence: Iterable[str]) -> str | None:
    words = _stems(sentence)
    if not words:
        return None
    best, best_share = None, 0.0
    for text in evidence:
        for candidate in _sentences(_BREADCRUMB.sub(" ", text)):
            if _MARKER.search(candidate) is None:
                continue
            share = len(words & _stems(candidate)) / len(words)
            if share > best_share:
                best, best_share = candidate, share
    return best if best_share >= _MIN_SHARED else None


def _swapped(answer: tuple[set[str], set[str]], source: tuple[set[str], set[str]]) -> bool:
    a_left, a_right = answer
    s_left, s_right = source
    # Only the words that tell the two roles apart: context shared by both halves of the
    # source («отвечает», «за планирование») says nothing about who stands where.
    principal, substitute = s_left - s_right, s_right - s_left
    if not substitute or not a_right:
        return False
    answer_sub = a_right - a_left
    if not answer_sub:
        return False
    # The answer's substitute is the regulation's principal, not its substitute...
    named_principal = len(answer_sub & principal) > len(answer_sub & substitute)
    # ...and the regulation's substitute is on the answer's principal side.
    substitute_moved = bool(substitute & a_left) and not (substitute & a_right)
    return named_principal and substitute_moved


def find_inversion(answer: str, evidence: Sequence[str]) -> Inversion | None:
    """The first answer sentence that states a substitution backwards, or `None`."""
    for sentence in _sentences(strip_citation_markers(answer)):
        halves = _halves(sentence)
        if halves is None:
            continue
        source = _source_for(sentence, evidence)
        if source is None:
            continue
        source_halves = _halves(source)
        if source_halves is not None and _swapped(halves, source_halves):
            return Inversion(answer_sentence=sentence, source_sentence=source)
    return None


def source_quote(inversion: Inversion) -> str:
    """The fragment's own sentence, without its clause number, as a safe extractive answer."""
    text = re.sub(r"^\s*\d+(?:\.\d+)*\.?\s*", "", inversion.source_sentence).strip()
    return text[:1].upper() + text[1:] if text else inversion.source_sentence


def content_stems(text: str) -> set[str]:
    """The word stems of `text`, the unit both checks here compare."""
    return _stems(strip_citation_markers(text))


__all__ = ["Inversion", "content_stems", "find_inversion", "source_quote"]
