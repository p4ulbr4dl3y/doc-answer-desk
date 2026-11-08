"""Price a reward change on paper: the terms must move only where they should.

`reward_delta` and `best_of_n` exist so a term can be argued about before a T4 minute is spent, and
both read numbers out of files that a live loop wrote. That makes them exactly the kind of tool that
is quietly wrong - a missing set row, a prompt rebuilt from the wrong messages, a sample picked by a
stale reward - while printing a plausible table. The cases below pin the three ways it could lie:
the fact is in the window (no penalty), the fact is not (penalty), and the set cannot judge the row
at all (the row must be dropped, not scored).

    uv run pytest tests/test_reward_delta.py
"""

from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "labs"))

import best_of_n
import reward_delta

CHUNK = "295b6f1a2c3d4e5f"
FACT = "Объём составил 12,5 млрд рублей"


def source(reference: str = FACT, fragment: str = FACT) -> dict:
    return {
        "meta": {"id": "r1", "reference": reference, "category": "positive"},
        "prompt": [
            {"role": "system", "content": "Ты отвечаешь по фрагментам."},
            {"role": "user", "content": f"Вопрос: какой объём?\n\n[{CHUNK}] {fragment}"},
        ],
    }


def answer(text: str) -> dict:
    return {
        "id": "r1",
        "refused": False,
        "answer": text,
        "window_ids": [CHUNK],
        "window_text": "",
        "seconds": 1.0,
    }


def test_a_fact_in_the_window_is_paid_and_never_penalised() -> None:
    new, old = reward_delta.rescore(answer(f"{FACT} [{CHUNK}]."), source())
    assert new == 2.0, "факт и валидная ссылка стоят 2.0"
    assert old == new, "строка с фактом в окне не должна трогаться новой карательной статьёй"


def test_an_answer_without_the_fact_costs_more_than_declining() -> None:
    # Окно без эталона: числа в ответе нет ни в промпте, ни в наблюдениях.
    new, old = reward_delta.rescore(
        answer(f"Объём составил 99,9 млрд рублей [{CHUNK}]."), source(fragment="ничего про объём")
    )
    assert new == -0.75, "уверенный чужой срез должен стоить дороже отказа (-0.5)"
    assert old == 0.0, "до правки тот же ответ платил ноль - вот откуда выгода врать"


def test_the_window_is_the_prompt_the_set_handed_over() -> None:
    # Факт лежит не в промпте, а в наблюдении вчерашнего прогона поиска: мир собирается из обоих.
    row = answer(f"{FACT} [{CHUNK}].")
    row["window_text"] = f"[{CHUNK}] {FACT}"
    new, old = reward_delta.rescore(row, source(fragment="ничего про объём"))
    assert new == 2.0, "наблюдение поиска - часть того, что модель видела"
    assert old == new


def test_a_row_the_set_cannot_judge_is_dropped() -> None:
    assert reward_delta.rescore(answer(f"{FACT} [{CHUNK}]."), source(reference="")) is None


def test_the_best_sample_is_the_one_the_reward_likes() -> None:
    good = answer(f"{FACT} [{CHUNK}].")
    bad = answer(f"Объём составил 99,9 млрд рублей [{CHUNK}].")
    picked = best_of_n.pick([bad, good], source())
    assert picked is not None
    assert picked["answer"] == good["answer"]
    assert picked["reward"] == 2.0, "награда выбранной строки перечитывается, а не берётся из файла"


def test_equal_samples_keep_the_earlier_one() -> None:
    first = answer(f"{FACT} [{CHUNK}].")
    second = answer(f"{FACT} [{CHUNK}].")
    second["seconds"] = 9.0
    picked = best_of_n.pick([first, second], source())
    assert picked is not None
    assert picked["seconds"] == 1.0, "ничьи решает порядок семплов"


def test_the_tool_runs_end_to_end_on_files(tmp_path: pathlib.Path, capsys) -> None:
    row = answer(f"Объём составил 99,9 млрд рублей [{CHUNK}].")
    row["reward"] = 0.0
    run = tmp_path / "run.jsonl"
    run.write_text(json.dumps(row) + "\n")
    cut = tmp_path / "set.jsonl"
    cut.write_text(json.dumps(source(fragment="ничего про объём")) + "\n")
    assert reward_delta.main(["--run", str(run), "--set", str(cut)]) == 0
    printed = capsys.readouterr().out
    assert "строк с наградой: 1" in printed
    assert "было 0.0 стало -0.75" in printed


def test_the_previous_best_of_n_file_is_not_read_back_as_a_sample(tmp_path: pathlib.Path) -> None:
    for name in ("run-1.jsonl", "run-2.jsonl", "run-1-best.jsonl"):
        (tmp_path / name).write_text("\n")
    picked = best_of_n.sample_paths(
        [str(tmp_path / "run-*.jsonl")], str(tmp_path / "run-1-best.jsonl")
    )
    assert [path.name for path in picked] == ["run-1.jsonl", "run-2.jsonl"]
