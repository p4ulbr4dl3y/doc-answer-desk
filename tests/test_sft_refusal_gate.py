"""The refusal gate: a refusal must not be trained on a window that holds the answer.

These cases are the defect that invalidated the refusal column for four training runs: 377 of
1752 rows said "во фрагментах нет сведений" while quoting their own `reference` verbatim in the
window. The gate is a string comparison, so every case here is cheap and exact.

    uv run pytest tests/test_sft_refusal_gate.py
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "labs"))

from sft_merge import reason

REFERENCE = "доход может формироваться за счет комиссий за предоставление событий"


def row(
    window: str, *, variant: str = "refusal", refused: bool = True, text: str | None = None
) -> dict:
    answer = text if text is not None else "во фрагментах нет сведений о доходе."
    return {
        "meta": {"variant": variant},
        "reference": REFERENCE,
        "target": {"text": answer, "refused": refused},
        "messages": [{"role": "system", "content": "..."}, {"role": "user", "content": window}],
    }


def test_reference_in_window_is_rejected() -> None:
    window = f"Фрагмент [a1b2c3d4]: {REFERENCE}, необходимых для исполнения смарт-контрактов."
    assert reason(row(window)) == "refusal-on-visible-fact"


def test_unrelated_window_passes() -> None:
    window = "Фрагмент [a1b2c3d4]: ключевая ставка в августе 2023 года составила 12,0%."
    assert reason(row(window)) is None


def test_positive_rows_are_not_affected() -> None:
    """A positive *should* quote its reference; only refusals are contradictory."""
    window = f"Фрагмент [a1b2c3d4]: {REFERENCE}."
    row_with_fact = row(window, variant="positive", refused=False, text=f"{REFERENCE}. [a1b2c3d4]")
    assert reason(row_with_fact) is None


def test_refusal_that_answered_still_reports_its_own_reason() -> None:
    """The older rule keeps firing first, so the message stays the one that explains the row."""
    window = f"Фрагмент [a1b2c3d4]: {REFERENCE}."
    assert reason(row(window, refused=False)) == "refusal-that-answered"


def test_positive_without_a_citation_is_rejected() -> None:
    """The prompt demands an id on every fact; an uncited positive teaches the opposite."""
    window = f"Фрагмент [a1b2c3d4]: {REFERENCE}."
    uncited = row(window, variant="positive", refused=False, text=f"{REFERENCE}.")
    assert reason(uncited) == "positive-without-citation"


def test_positive_with_a_citation_passes() -> None:
    window = "Фрагмент [a1b2c3d4]: пеня 500 рублей за каждый день просрочки."
    cited = row(window, variant="positive", refused=False, text=f"{REFERENCE}. [a1b2c3d4]")
    assert reason(cited) is None
