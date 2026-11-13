"""Deterministic number grounding for an answer.

A prompt can ask a model not to substitute a neighbouring row; it cannot make the model
obey. This check runs after generation and compares every number in the answer with the
text of the chunks the answer actually cites. A sentence whose numbers are not there is
removed; an answer with nothing left is a refusal. The rule is structural, not a list of
domain words, so a new corpus needs no new regexes.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from ocrrag_core import Citation, Hit

from .citations import CITATION_RE, citation_markers, resolve_citations
from .terms import query_terms

#: A number as a reader writes it: `30,29`, `1 234`, `2027`, `(1 367 565)`.
NUMBER_RE = re.compile(r"(?<![\w/])\d[\d\s\u00a0\u202f.,]*\d?(?![\w/])")
#: Sentence boundaries used by the answer body; a marker may follow the punctuation.
SENTENCE_RE = re.compile(r"(?<=[.!?…])\s+(?=[А-ЯЁA-Z0-9«\"“])|\n{2,}")
#: A quoted title, a capitalised name, or a Latin product - the things a model invents.
QUOTED_RE = re.compile(r"[«\"“]([^»\"”]{3,80})[»\"”]")
NAME_RE = re.compile(r"\b([А-ЯЁA-Z][а-яёa-z\-]{2,})\b")
# Sentence framing, not a claim about the world: `Ответ`, `Итого`, `Да`. A proper name
# that opens a sentence is not in this set and is checked like any other.
NAME_STOP = frozenset(
    {
        "ответ",
        "ответы",
        "итог",
        "итого",
        "вывод",
        "верно",
        "неверно",
        "да",
        "нет",
        "это",
        "сумма",
        "суммы",
        "величина",
        "значение",
        "размер",
        "объем",
        "объём",
        "количество",
        "число",
        "показатель",
        "данные",
        "фрагмент",
        "фрагментах",
        "таблица",
        "таблице",
        "столбец",
        "строка",
        "раздел",
        "согласно",
        "например",
        "также",
        "однако",
        "при",
        "для",
        "в",
        "на",
        "по",
        "из",
        "от",
        "до",
        "не",
        "если",
        "когда",
        "где",
        "что",
        "как",
        "сколько",
        "почему",
        "все",
        "его",
        "её",
        "их",
        "только",
        "кроме",
        "сначала",
        "затем",
        "теперь",
    }
)

REFUSAL_TEXT = "В цитируемых фрагментах нет числа, которое подтверждает этот ответ."


@dataclass(frozen=True)
class Verification:
    """The answer after unsupported numeric sentences were removed."""

    text: str
    unsupported: tuple[str, ...] = ()
    dropped_sentences: int = 0
    added_citations: tuple[str, ...] = ()

    @property
    def changed(self) -> bool:
        return bool(self.unsupported or self.added_citations or self.dropped_sentences)

    @property
    def empty(self) -> bool:
        return not self.text.strip()


@dataclass(frozen=True)
class Grounding:
    """The answer after both checks, ready for `Answer`."""

    text: str
    citations: tuple[Citation, ...]
    refused: bool
    status: str = "ok"
    repaired: bool = False


#: One in four content words is the floor: a fragment that shares less is about another
#: question, while a table answer often matches only the row label and one header word.
MIN_QUERY_COVERAGE = 0.25
#: The model sometimes writes a refusal in prose without setting the flag: "в фрагментах
#: не найдено...". A factual answer with no numbers and this framing is a refusal, not a
#: claim; the pattern is question-answer grammar, not corpus vocabulary.
NO_DATA_RE = re.compile(
    r"\b(?:не\s+найден[оаы]|нет\s+(?:информации|данных|сведений)|не\s+содержится|"
    r"не\s+указан[оаы]|не\s+упоминается|отсутству(?:ет|ют)\s+(?:информация|сведения|данные))\b",
    re.IGNORECASE,
)


def _query_coverage(query: str, cited_texts: Sequence[str]) -> float | None:
    """Share of the question's content words that the cited fragments actually contain.

    An answer can quote a real number from a real fragment and still be about another
    question: a document may mention the asked entity in passing while the value comes
    from a neighbouring row or an unrelated table. The check is the cheapest signal that
    separates "the fragment answers this question" from "the fragment merely shares a
    word with it"; the threshold is a policy constant, not a corpus list.
    """
    terms = tuple(dict.fromkeys(query_terms(query)))
    if len(terms) < 2:
        return None
    joined = " ".join(cited_texts).casefold().replace("ё", "е")
    return sum(1 for term in terms if term in joined) / len(terms)


def ground_answer(
    text: str,
    citations: Sequence[Citation],
    seen: Mapping[str, Hit],
    earlier: Mapping[str, Citation],
    *,
    query: str,
    max_citations: int,
) -> Grounding:
    """Run numeric and name grounding, repairing citations where a shown chunk proves it.

    The function owns the fail-closed policy: a sentence without support is removed, an
    answer with nothing left becomes a refusal, and a citation that no longer occurs in
    the body is dropped. It never invents a citation: `seen` is exactly what the model saw.
    """
    if not text.strip():
        return Grounding(text=REFUSAL_TEXT, citations=(), refused=True, status="empty")

    candidates = {
        chunk_id: str(getattr(getattr(hit, "chunk", None), "text", ""))
        for chunk_id, hit in seen.items()
    }
    status = "ok"
    checked = verify_numbers(text, citation_texts(citations, seen, earlier), candidates=candidates)
    if checked.changed:
        status = f"numbers:{checked.dropped_sentences}"
        text = checked.text
        citations = list(citations)
        if checked.added_citations:
            extra = resolve_citations(checked.added_citations, seen, earlier, text=text)
            have = {item.chunk_id for item in citations}
            citations.extend(item for item in extra if item.chunk_id not in have)
            citations = citations[:max_citations]
        if checked.empty:
            return Grounding(text=REFUSAL_TEXT, citations=(), refused=True, status=status)
        cited = set(citation_markers(text))
        citations = [item for item in citations if item.chunk_id in cited]

    from .evidence import verify_evidence

    evidence = verify_evidence(
        text,
        citation_texts(citations, seen, earlier),
        query=query,
        candidates=candidates,
    )
    if evidence.changed:
        detail = ";".join(evidence.unsupported)[:80]
        step = f"evidence:{evidence.dropped_sentences}:{detail}"
        status = f"{status};{step}" if status != "ok" else step
        text = evidence.text
        citations = list(citations)
        if evidence.added_citations:
            extra = resolve_citations(evidence.added_citations, seen, earlier, text=text)
            have = {item.chunk_id for item in citations}
            citations.extend(item for item in extra if item.chunk_id not in have)
            citations = citations[:max_citations]
        if not text.strip():
            return Grounding(text=REFUSAL_TEXT, citations=(), refused=True, status=status)
        cited = set(citation_markers(text))
        citations = [item for item in citations if item.chunk_id in cited]

    if not number_set(text) and NO_DATA_RE.search(text):
        return Grounding(text=REFUSAL_TEXT, citations=(), refused=True, status="no_data")

    coverage = _query_coverage(query, citation_texts(citations, seen, earlier))
    if coverage is not None and coverage < MIN_QUERY_COVERAGE:
        step = f"coverage:{coverage:.2f}"
        status = f"{status};{step}" if status != "ok" else step
        return Grounding(text=REFUSAL_TEXT, citations=(), refused=True, status=status)

    names = verify_entities(text, citation_texts(citations, seen, earlier), query=query)
    if names.changed:
        status += f";names:{names.dropped_sentences}:{','.join(names.unsupported)[:80]}"
        text = names.text
        if names.empty:
            return Grounding(text=REFUSAL_TEXT, citations=(), refused=True, status=status)
        cited = set(citation_markers(text))
        citations = [item for item in citations if item.chunk_id in cited]
    return Grounding(
        text=text,
        citations=tuple(citations),
        refused=False,
        status=status,
        repaired=bool(checked.added_citations or evidence.added_citations),
    )


def number_set(text: str) -> set[str]:
    """Normalised numbers from prose, ignoring `[chunk_id]` markers.

    The normal form is what a reader means, not the typography: `30,29`, `30.29` and
    `30,290` are different numbers, while `1 234` and `1234` are the same one.
    """
    prose = CITATION_RE.sub(" ", text or "")
    out: set[str] = set()
    for raw in NUMBER_RE.findall(prose):
        cleaned = raw.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
        cleaned = cleaned.strip("()").replace(",", ".")
        cleaned = cleaned.rstrip(".")
        if not cleaned:
            continue
        try:
            value = float(cleaned)
        except ValueError:
            continue
        if math.isfinite(value):
            out.add(f"{value:.12g}")
    return out


def sentence_numbers(sentence: str) -> set[str]:
    return number_set(sentence)


def verify_numbers(
    text: str,
    cited_texts: Sequence[str],
    *,
    extra_numbers: Sequence[str] = (),
    candidates: Mapping[str, str] | None = None,
) -> Verification:
    """Drop sentences with a number that no cited chunk contains.

    `extra_numbers` lets a caller treat numbers from the question as expected context;
    the production answerer passes none: an echoed year that the evidence does not carry
    is exactly the near-miss the answer must not present as data.

    `candidates` are chunks the model saw but did not cite. When one of them carries every
    number in an otherwise unsupported sentence, the sentence is kept and that chunk is
    added as a citation. Dropping a correct answer because the model cited a neighbouring
    table fragment is not a reliability win; re-attaching the fragment that proves the
    claim is.
    """
    support = number_set("\n".join(cited_texts))
    for raw in extra_numbers:
        support |= number_set(raw)
    got = number_set(text)
    if not (got - support):
        return Verification(text=text)

    kept: list[str] = []
    dropped = 0
    unsupported: set[str] = set()
    added: list[str] = []
    for sentence in SENTENCE_RE.split(text):
        sentence = sentence.strip()
        if not sentence:
            continue
        missing = sentence_numbers(sentence) - support
        if not missing:
            kept.append(sentence)
            continue
        chosen = _supporting_candidate(missing, candidates or {})
        if chosen is None:
            dropped += 1
            unsupported |= missing
            continue
        chunk_id, chunk_text = chosen
        kept.append(_cite(sentence, chunk_id))
        support |= number_set(chunk_text)
        if chunk_id not in added:
            added.append(chunk_id)
    return Verification(
        text=" ".join(kept).strip(),
        unsupported=tuple(sorted(unsupported)),
        dropped_sentences=dropped,
        added_citations=tuple(added),
    )


def verify_entities(
    text: str,
    cited_texts: Sequence[str],
    *,
    query: str = "",
    extra_numbers: Sequence[str] = (),
) -> Verification:
    """Drop sentences that introduce a name the cited chunks never mention.

    A name already present in the question is allowed to be echoed: the reader supplied
    it. A new name is a claim about the corpus and has to appear in the cited text.
    Matching is on a four-letter stem so Russian inflection does not turn a correct answer
    into a refusal. Numbers are handled by `verify_numbers`; this check is for names and
    quoted titles, not for domain vocabulary.
    """
    cited = re.sub(r"\s+", " ", " ".join(cited_texts).lower())
    asked = re.sub(r"\s+", " ", query.lower())
    if extra_numbers:
        asked += " " + " ".join(extra_numbers)
    kept: list[str] = []
    missing: list[str] = []
    dropped = 0
    for sentence in SENTENCE_RE.split(text):
        sentence = sentence.strip()
        if not sentence:
            continue
        names = _ungrounded_names(sentence, cited, asked)
        if names:
            dropped += 1
            missing.extend(names)
            continue
        kept.append(sentence)
    return Verification(
        text=" ".join(kept).strip(),
        unsupported=tuple(missing),
        dropped_sentences=dropped,
    )


def _ungrounded_names(sentence: str, cited: str, asked: str) -> list[str]:
    out: list[str] = []
    prose = CITATION_RE.sub(" ", sentence)
    opened = NAME_RE.match(prose.lstrip())
    if opened and opened.group(1).casefold() in NAME_STOP:
        prose = prose.lstrip()[opened.end() :]
    for span in QUOTED_RE.findall(prose):
        normal = re.sub(r"\s+", " ", span.lower()).strip()
        if normal not in asked and normal not in cited:
            out.append(span)
    for name in NAME_RE.findall(prose):
        if name.casefold() in NAME_STOP:
            continue
        stem = name.lower()[:4]
        if re.search(r"\b" + re.escape(stem), asked):
            continue
        if not re.search(r"\b" + re.escape(stem), cited):
            out.append(name)
    return out


def _supporting_candidate(
    missing: set[str], candidates: Mapping[str, str]
) -> tuple[str, str] | None:
    """The shortest shown chunk that carries every missing number."""
    best: tuple[str, str] | None = None
    for chunk_id, chunk_text in candidates.items():
        if missing <= number_set(chunk_text) and (best is None or len(chunk_text) < len(best[1])):
            best = (chunk_id, chunk_text)
    return best


def _cite(sentence: str, chunk_id: str) -> str:
    """Add a marker without duplicating one and without pushing it past the period."""
    if chunk_id in citation_markers(sentence):
        return sentence
    marker = f"[{chunk_id}]"
    stripped = sentence.rstrip()
    if stripped and stripped[-1] in ".!?…":
        return f"{stripped[:-1]} {marker}{stripped[-1]}"
    return f"{stripped} {marker}"


def citation_texts(
    citations: Sequence[object],
    seen: Mapping[str, object],
    earlier: Mapping[str, object],
) -> list[str]:
    """Text of the chunks an answer cites, from this turn or from history.

    `seen` holds `Hit` objects for this turn; `earlier` holds `Citation` objects for
    previous turns. A citation that resolves to neither contributes no support, which is
    the fail-closed direction.
    """
    out: list[str] = []
    for citation in citations:
        chunk_id = str(getattr(citation, "chunk_id", ""))
        hit = seen.get(chunk_id)
        if hit is not None:
            chunk = getattr(hit, "chunk", None)
            text = getattr(chunk, "text", "")
            if text:
                out.append(str(text))
            continue
        prior = earlier.get(chunk_id)
        snippet = getattr(prior, "snippet", "")
        if snippet:
            out.append(str(snippet))
    return out


__all__ = [
    "NUMBER_RE",
    "REFUSAL_TEXT",
    "Grounding",
    "Verification",
    "citation_texts",
    "ground_answer",
    "number_set",
    "sentence_numbers",
    "verify_entities",
    "verify_numbers",
]
