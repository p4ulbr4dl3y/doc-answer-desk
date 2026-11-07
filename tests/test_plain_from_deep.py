"""The repair pass must not launder a refusal into an answer the prompt cannot support.

The cheap half of reusing the deep traces is replacing a plain *refusal* target with the answer
the trace produced, keeping the plain prompt and the plain split. Every way that can go wrong is
silent: an answer whose citation points at a fragment the plain window does not contain, an answer
that carries no reference sentence, a positive quietly overwritten. So each gate gets a row.

    uv run pytest tests/test_plain_from_deep.py
"""

from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "labs"))

import plain_from_deep
from plain_from_deep import check, question_key, repair, target_of

REFERENCE = "выручка выросла на 12 процентов до 300 миллионов рублей"
FRAGMENT_A = "aaaaaaaaaaaaaaaa"
FRAGMENT_B = "bbbbbbbbbbbbbbbb"
WINDOW_TEXT = "Выручка выросла на 12 процентов до 300 миллионов рублей по итогам года."
OTHER_TEXT = "Совет директоров утвердил новый состав комитета по аудиту."


def plain_row(*, target: dict | str | None = None, window: str = WINDOW_TEXT) -> dict:
    value = {"text": "во фрагментах нет сведений о выручке", "refused": True}
    return {
        "id": "plain-1",
        "question": "Какая выручка за год?",
        "reference": REFERENCE,
        "messages": [
            {"role": "system", "content": "Ты - ассистент по документам."},
            {"role": "user", "content": f"Вопрос: Какая выручка за год?\n\n{window}"},
        ],
        "target": value if target is None else target,
        "meta": {"variant": "refusal", "split": "train", "document_id": "doc-1"},
        "checks": {},
    }


def deep_row(answer: str, cited_in_window: str = FRAGMENT_A) -> dict:
    return {
        "meta": {
            "id": "deep-1",
            "variant": "answer",
            "query": "Какая выручка за год?",
            "document_id": "doc-1",
            "reference": REFERENCE,
        },
        "prompt": [
            {"role": "system", "content": "Ты - ассистент по поиску в документах."},
            {
                "role": "user",
                "content": f"Вопрос: Какая выручка за год?\n\n[{cited_in_window}] {WINDOW_TEXT}",
            },
        ],
        "completion": answer,
    }


def test_an_answer_citing_a_fragment_inside_the_plain_window_is_a_repair():
    row = plain_row(window=f"[{FRAGMENT_A}] {WINDOW_TEXT}\n[{FRAGMENT_B}] {OTHER_TEXT}")
    answer = f"Выручка выросла на 12 процентов до 300 миллионов рублей [{FRAGMENT_A}]."
    assert check(row, deep_row(answer)) is None


def test_an_answer_citing_a_fragment_the_plain_window_lacks_is_refused():
    # The deep trace cites B, the plain prompt only carries A: the target would point at a
    # fragment the model cannot see, which is exactly the invented-citation defect.
    row = plain_row(window=f"[{FRAGMENT_A}] {WINDOW_TEXT}")
    answer = f"Выручка выросла на 12 процентов до 300 миллионов рублей [{FRAGMENT_B}]."
    assert check(row, deep_row(answer, cited_in_window=FRAGMENT_B)) == "cites-outside-plain-window"


def test_an_answer_without_the_reference_sentence_is_refused():
    row = plain_row(window=f"[{FRAGMENT_A}] {WINDOW_TEXT}")
    assert check(row, deep_row(f"Выручка выросла [{FRAGMENT_A}].")) == "fact-not-in-deep-answer"


def test_an_answer_that_opens_by_denying_is_refused():
    row = plain_row(window=f"[{FRAGMENT_A}] {WINDOW_TEXT}")
    answer = (
        "Во фрагментах нет точной выручки, хотя выручка выросла на 12 процентов до 300 "
        f"миллионов рублей [{FRAGMENT_A}]."
    )
    assert check(row, deep_row(answer)) == "answer-opens-with-denial"


def test_a_refusal_on_a_window_without_the_fact_is_not_repaired():
    # Nothing to answer from: the refusal is right, and the deep answer is hallucinating here.
    row = plain_row(window=f"[{FRAGMENT_A}] {OTHER_TEXT}")
    answer = f"Выручка выросла на 12 процентов до 300 миллионов рублей [{FRAGMENT_A}]."
    assert check(row, deep_row(answer)) == "fact-not-in-plain-window"


def test_the_repair_keeps_the_prompt_and_the_split_and_marks_itself():
    row = plain_row(window=f"[{FRAGMENT_A}] {WINDOW_TEXT}")
    answer = f"Выручка выросла на 12 процентов до 300 миллионов рублей [{FRAGMENT_A}]."
    fixed = repair(row, deep_row(answer), before="refusal-on-visible-fact")
    assert fixed["messages"] == row["messages"]
    assert fixed["meta"]["split"] == "train"
    assert fixed["meta"]["variant"] == "positive"
    assert fixed["meta"]["repair"]["deep_id"] == "deep-1"
    text, refused = target_of(fixed)
    assert refused is False
    assert text == answer
    # The source row keeps its own target: the repair must be a copy.
    assert target_of(row)[1] is True
    assert fixed["checks"] == {
        "ref_in_chunk": True,
        "source_in_window": True,
        "source_cited": True,
        "fact_in_answer": True,
    }


def test_a_string_shaped_target_stays_a_string_and_a_dict_stays_a_dict():
    row = plain_row(window=f"[{FRAGMENT_A}] {WINDOW_TEXT}")
    answer = f"Выручка выросла на 12 процентов до 300 миллионов рублей [{FRAGMENT_A}]."
    as_dict = repair(row, deep_row(answer), before="x")
    assert isinstance(as_dict["target"], dict)
    row_string = plain_row(
        window=f"[{FRAGMENT_A}] {WINDOW_TEXT}",
        target=str({"text": "нет сведений", "refused": True}),
    )
    as_string = repair(row_string, deep_row(answer), before="x")
    assert isinstance(as_string["target"], str)
    assert target_of(as_string) == (answer, False)


def test_the_question_key_ignores_case_and_spacing():
    assert question_key("  Какая   ВЫРУЧКА\nза год? ") == question_key("какая выручка за год?")


def test_the_cli_repairs_only_refusals_and_leaves_val_alone(tmp_path: pathlib.Path):
    reference_fragment = f"[{FRAGMENT_A}] {WINDOW_TEXT}"
    train = plain_row(window=reference_fragment)
    val = {**plain_row(window=reference_fragment), "id": "plain-2"}
    val["meta"] = {**val["meta"], "split": "val"}
    positive = {
        **plain_row(window=reference_fragment),
        "id": "plain-3",
        "target": {"text": f"Выручка 300 миллионов рублей [{FRAGMENT_A}].", "refused": False},
    }
    positive["meta"] = {**positive["meta"], "variant": "positive"}
    plain = tmp_path / "plain.jsonl"
    plain.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in (train, val, positive)) + "\n",
        encoding="utf-8",
    )
    deep = tmp_path / "deep.jsonl"
    answer = f"Выручка выросла на 12 процентов до 300 миллионов рублей [{FRAGMENT_A}]."
    deep.write_text(json.dumps(deep_row(answer), ensure_ascii=False) + "\n", encoding="utf-8")

    out = tmp_path / "out"
    assert (
        plain_from_deep.main(["--plain", str(plain), "--deep", str(deep), "--out", str(out)]) == 0
    )
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["repaired"] == 1
    assert report["repaired_left_alone_in_val_and_test"] == 1
    rows = [
        json.loads(line)
        for line in (out / "train.jsonl").read_text(encoding="utf-8").splitlines()
        if line
    ]
    assert len(rows) == 3
    by_id = {row["id"]: row for row in rows}
    assert target_of(by_id["plain-1"]) == (answer, False)
    assert target_of(by_id["plain-2"])[1] is True
    assert target_of(by_id["plain-3"])[1] is False
    assert by_id["plain-3"]["meta"].get("repair") is None


def test_a_list_shaped_completion_yields_the_assistant_text():
    # All 559 answer rows in deep-v2 store `completion` as a list of messages. `str()` of that
    # passed the loose fact gate and 406 redrawn targets became the repr of a list.
    row = deep_row("unused")
    row["completion"] = [
        {"role": "assistant", "content": f"{REFERENCE} [{FRAGMENT_A}]."},
        {"role": "user", "content": "и что дальше?"},
    ]
    assert plain_from_deep.answer_of(row) == f"{REFERENCE} [{FRAGMENT_A}]."
    assert plain_from_deep.looks_serialised(str(row["completion"])) is True
    assert plain_from_deep.check(plain_row(window=f"[{FRAGMENT_A}] {WINDOW_TEXT}"), row) is None


def test_a_serialised_target_is_refused_even_when_the_fact_is_inside_it():
    row = deep_row("unused")
    reference = REFERENCE
    row["completion"] = [
        {"role": "assistant", "content": f"{reference} [{FRAGMENT_A}]"},
    ]
    plain = plain_row(window=f"[{FRAGMENT_A}] {WINDOW_TEXT}")
    assert plain_from_deep.check(plain, row) is None
    broken = {**row, "completion": str(row["completion"])}
    assert plain_from_deep.check(plain, broken) == "answer-is-serialised-data"


def test_a_refusal_twin_of_a_positive_is_dropped():
    # Six ids in the plain file carry two rows with the same window, one answering and one
    # refusing. A prompt with two targets teaches the average of them.
    import plain_from_deep_window as window

    fragment = f"[{FRAGMENT_A}] {WINDOW_TEXT}"
    positive = {
        **plain_row(window=fragment),
        "id": "p-ok",
        "target": {"text": "Ответ [a].", "refused": False},
    }
    refusal = {**plain_row(window=fragment), "id": "p-no"}
    elsewhere = {**plain_row(window=f"[{FRAGMENT_B}] {OTHER_TEXT}"), "id": "p-other"}
    kept, dropped = window.drop_contradictions([positive, refusal, elsewhere])
    assert dropped == 1
    assert [row["id"] for row in kept] == ["p-ok", "p-other"]
