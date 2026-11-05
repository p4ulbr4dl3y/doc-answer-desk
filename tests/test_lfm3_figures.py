"""The figure metric's own rules: what counts as outside the window, and what a colliding key means.

Both assertions come from bugs that had already happened:

- the dataset shares one `id` between a positive row and its refusal, and a bare-`id` map silently
  overwrote half the windows, so a metric that "found nothing" was really reading half the data;
- a figure from the neighbouring cell of the same table is grounded, and the gold-based rule counted
  it against the model - the report said 16 rows of invention where the honest number was zero.
"""

from __future__ import annotations

import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "labs"))

from lfm3_figures import windows  # noqa: E402


def row(key: str, window: str) -> dict:
    return {
        "meta": {"id": key.rsplit(":", 1)[0], "variant": key.rsplit(":", 1)[1]},
        "prompt": [
            {"role": "system", "content": "s"},
            {"role": "user", "content": window},
        ],
    }


def test_a_shared_id_does_not_overwrite_a_window() -> None:
    """`doc:positive` and `doc:refusal` are two rows; one key per row, or the metric reads half."""
    served = windows([row("doc:positive", "окно 1"), row("doc:refusal", "окно 2")])
    assert served == {"doc:positive": "окно 1", "doc:refusal": "окно 2"}


def test_the_same_key_twice_is_an_error_not_a_silent_overwrite() -> None:
    with pytest.raises(SystemExit):
        windows([row("doc:positive", "первое"), row("doc:positive", "второе")])


def test_the_figures_metric_ignores_the_gold_and_uses_the_window(tmp_path: pathlib.Path) -> None:
    """A number that stands in the window is grounded even when the gold answer never mentions it."""
    from facts import canonical, figures_outside

    window = "Фрагмент [aa11]: Кредиты 60 050 | Депозиты 12 345"
    answer = "Кредиты 60 050 млн руб., депозиты 12 345 млн руб. [aa11]"
    assert figures_outside(answer, window) == set()
    # A number the model invented is still caught, otherwise the metric proves nothing. The set is
    # canonical - spaces a PDF uses as thousands separators are stripped (`facts.canonical`).
    assert figures_outside(answer + " Всего 77 777.", window) == {canonical("77 777")}
