"""The prompt markup the labs parse, and the judge data built from it.

Both are couplings to something outside the labs: the served prompt shape and the dataset's label.
A change in either would quietly change what the numbers mean, so they are asserted here.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "labs"))

from prompt_parts import answer_of, question_of, split_hits
from sufficiency_data import render

# The served shape, copied from `ocrrag_lib_answer.user_message`: evidence first, question
# last. A fixture in the old order would still parse most tests and quietly stop describing
# what production sends.
SERVED = [
    {"role": "system", "content": "правила"},
    {
        "role": "user",
        "content": (
            "Уже найденные фрагменты:\n"
            "[aa11bb22cc33dd44] document=d1 pages=1-2\n"
            "Договор аренды. Ставка 12 процентов годовых.\n"
            "[ee55ff66aa77bb88] document=d2 pages=3-3\n"
            "Пеня 0,1 процента за день просрочки.\n"
            "\n"
            "Вопрос: Какая ставка аренды?"
        ),
    },
]


def test_the_question_is_the_last_question_in_the_prompt():
    assert question_of(SERVED) == "Какая ставка аренды?"


def test_fragments_keep_the_order_the_retriever_served():
    _, fragments = split_hits(SERVED)
    assert fragments == [
        "Договор аренды. Ставка 12 процентов годовых.",
        "Пеня 0,1 процента за день просрочки.",
    ]


def test_a_fragment_header_is_what_separates_fragments_not_a_blank_line():
    # Fragments carry their own newlines; only the `[id] document=` head starts a new one.
    prompt = [
        {
            "role": "user",
            "content": (
                "Уже найденные фрагменты:\n"
                "[aa11bb22cc33dd44] document=d1 pages=1-2\nстрока один\nстрока два\n"
                "[ee55ff66aa77bb88] document=d2 pages=3-3\nхвост\n\nВопрос: что?"
            ),
        }
    ]
    _, fragments = split_hits(prompt)
    assert fragments == ["строка один\nстрока два", "хвост"]


def test_the_judge_sees_every_fragment_and_only_the_heads_it_was_given():
    question, fragments = split_hits(SERVED)
    text = render(question, fragments, per_fragment_chars=13)
    assert text.startswith("Вопрос: Какая ставка аренды?")
    assert "Фрагмент 1:\nДоговор аренд" in text
    assert "Ставка 12" not in text, "the fragment head is the budget, not the whole fragment"
    # The eighth fragment must not vanish when the first ones are long: a dropped fragment turns an
    # answerable row into a "no data" row after the fact.
    assert "Фрагмент 2:" in text


def test_the_target_answer_is_read_out_of_either_shape():
    prose = "Штраф 500 [aa11bb22cc33dd44]."
    verdict = json.dumps({"answer": prose, "refusal": False}, ensure_ascii=False)
    assert answer_of([{"role": "assistant", "content": verdict}]) == prose
    assert answer_of(prose) == prose


def test_the_label_comes_from_the_variant_not_from_the_text():
    # A refusal row whose answer happens to be prose is still a refusal, and a positive row that
    # says "нет сведений" is a broken row, not a label. `sft_prompt_fix.py` quarantines those.
    from sufficiency_data import build

    rows = [
        {
            "prompt": SERVED,
            "meta": {
                "id": "x1",
                "variant": "refusal",
                "document_id": "d1",
                "kind": "plain",
                "target_json": True,
            },
        }
    ]
    directory = Path(__file__).resolve().parent / "_tmp_sufficiency"
    (directory / "in").mkdir(parents=True, exist_ok=True)
    (directory / "in" / "train.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8"
    )
    counts = build(directory / "in", directory / "out", per_fragment_chars=700)
    assert counts == {"train": 1}
    built = json.loads((directory / "out" / "train.jsonl").read_text(encoding="utf-8"))
    assert built["label"] == 1
    assert built["id"] == "x1"
    for leftover in sorted((directory / "out").glob("*")) + sorted((directory / "in").glob("*")):
        leftover.unlink()
    for leftover in (directory / "out", directory / "in", directory):
        leftover.rmdir()
