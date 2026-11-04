"""Which facts, in numbers, an answer actually contains.

Resemblance to the teacher's phrasing is not correctness, and `SequenceMatcher` will happily rank a
wrong number above another wrong number: on the v5 test rows the gold rate is 12.0%, v3 answered
8,5% (similarity 0.574) and v4 answered 15,0 (similarity 0.699). Nothing in that ordering is
about the document. So the report carries a second, blunter measure - the share of the gold's
numbers that appear in the answer - and a third one that resemblance cannot express at all: the
numbers the answer invented.

Rules that make the measure honest, each learned from a wrong version of it:

* A citation id is not a fact. `[340250ac01453a51]` is full of digits and matched every naive number
  pattern; citations are stripped first.
* `12,0%`, `12.0` and `12 %` are one fact. Numbers are canonicalised through `Decimal`, so the
  comparison is about value, not about punctuation.
* `1 200 000` and `1\u00a0200\u00a0000` are one number, not three. Separators are removed inside a
  run of digits; the thin and non-breaking spaces are what a PDF actually produces.
* One digit is not a fact. "3 пункта" usually comes from the question; two digits are already a
  document value. `MIN_DIGITS` says so out loud, and both callers use the same constant.
* The question's own figures are not the answer's obligation. A gold that says "в августе 2023
  года ставка 12,0%" has one fact the answer must carry, not two.
* Numbers from the question are not invented by the answer. The question is allowed to repeat its
  own figures; only figures the answer produced on its own count against it.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

# Citations are the ids of retrieved fragments: `[3f9c1d2e7b6a4c50]`, sometimes two in a row.
CITATION = re.compile(r"\[[0-9a-f]{6,}(?:\s*,\s*[0-9a-f]{6,})*\]", re.I)
# A number as a document writes it: digits, then groups of digits separated by spaces or thin
# spaces, then an optional decimal part. The unit does not matter and is not captured.
RAW_NUMBER = re.compile(r"\d[\d \u00a0\u202f]*(?:[.,]\d+)?")
MIN_DIGITS = 2


def strip_citations(text: str) -> str:
    return CITATION.sub(" ", text or "")


def canonical(raw: str) -> str | None:
    """One number, written so that equal values compare equal; None when it is not a fact."""
    digits = re.sub(r"[^\d.,]", "", raw).replace(",", ".")
    if len(re.sub(r"\D", "", digits)) < MIN_DIGITS:
        return None
    # `12.` and `12.0` and `12,00` are the same value; `1.234` is ambiguous (thousands or decimal),
    # and treating the document's own writing as a decimal is the safer reading, so it is not
    # re-interpreted here - it stays "1.234" unless it is a plain integer.
    try:
        value = Decimal(digits)
    except InvalidOperation:
        return None
    normalised = value.normalize()
    # `Decimal("12").normalize()` is `1.2E+1`; the exponent form would never match plain text again.
    if normalised == normalised.to_integral_value():
        return str(int(normalised))
    return format(normalised, "f")


def numbers(text: str) -> set[str]:
    """Every fact-sized number in the text, citations excluded, values canonicalised."""
    found: set[str] = set()
    for raw in RAW_NUMBER.findall(strip_citations(text)):
        value = canonical(raw)
        if value is not None:
            found.add(value)
    return found


def number_recall(gold: str, answer: str, question: str = "") -> float | None:
    """Share of the gold's numbers that the answer contains; None if the gold has none of its own.

    Figures the question already stated are not the answer's job to repeat: the gold of "какая
    ставка была в августе 2023 года?" contains 2023, and an answer of "12%" is complete. Counting
    the year made a correct answer score 0.5, which is the kind of number that sends a day of work
    in the wrong direction.
    """
    wanted = numbers(gold) - numbers(question)
    if not wanted:
        return None
    return len(wanted & numbers(answer)) / len(wanted)


def invented(gold: str, question: str, answer: str) -> set[str]:
    """Numbers the answer states that appear neither in the gold nor in the question.

    A wrong number that the model took from the wrong row of the table is not "invented" by this
    definition, and that is deliberate: telling the two apart needs the fragment text, which the
    eval file does not keep. What this does catch is a figure that exists nowhere in the task.
    """
    return numbers(answer) - numbers(gold) - numbers(question)
