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
# The same id written without brackets, which the model does: on the v3 test rows one answer said
# "(ed4afe725313ba84)" and every group of digits inside it was counted as a stated figure. A bare
# token is an id only when it is at least 12 hex characters *and* carries a letter: a plain number
# is a number, and no id is all digits often enough to matter.
# The bound was 16 and that was one bug short: v7's Q4_K_M wrote `f32f5c383573af183`, one character
# longer than the id it meant, so a `{16}` match found no word boundary at either end and the digits
# inside became three invented figures.
BARE_ID = re.compile(r"\b(?=[0-9a-f]*[a-f])[0-9a-f]{12,}\b", re.I)
# A number as a document writes it: digits, then groups of digits separated by spaces or thin
# spaces, then an optional decimal part. The unit does not matter and is not captured.
# The space class must include every space a PDF uses as a thousands separator: a non-breaking
# space was handled first, and a thin space (U+2009) still split "1 234" into two numbers that
# no answer could match.
RAW_NUMBER = re.compile(r"\d[\d \u00a0\u2007\u2009\u202f]*(?:[.,]\d+)?")
MIN_DIGITS = 2


def strip_citations(text: str) -> str:
    return BARE_ID.sub(" ", CITATION.sub(" ", text or ""))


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


def figures_outside(answer: str, window: str, question: str = "") -> set[str]:
    """Numbers the answer states that neither the window nor the question states.

    The question counts for the same reason `number_recall` subtracts it: an answer that quotes
    "за март 2025 года" back at a question about March 2025 states no figure of its own. Without
    the third argument the stand reported 19 fabrications in 16 rows and every one of them was
    the year from the question - a counter that is always wrong is worse than no counter.

    `invented` above compares with the gold and the question, which cannot tell a wrong figure from
    a quoted one: a number taken from the second row of a table is grounded and still missing from
    the gold. On the v3 test rows that reading reported 35 invented figures in 19 rows; comparing
    with the window instead, with the same normalisation, leaves one number in one row, and that
    number (69,2) is arithmetic on two figures the window does state (71,5 and +2,3%).

    Needs the fragment text, so the eval file has to keep it - `labs/lfm3_eval.py` writes `window`.
    """
    return numbers(answer) - numbers(window) - numbers(question)


def invented(gold: str, question: str, answer: str) -> set[str]:
    """Numbers the answer states that appear neither in the gold nor in the question.

    A wrong number that the model took from the wrong row of the table is not "invented" by this
    definition, and that is deliberate: telling the two apart needs the fragment text, which the
    eval file does not keep. What this does catch is a figure that exists nowhere in the task.
    """
    return numbers(answer) - numbers(gold) - numbers(question)
