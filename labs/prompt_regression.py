"""The five questions a prompt rewrite has to answer, built from rows that already exist.

A prompt change is proved by the cases it fails, and the golden set never held them: every
answerable row there is a row the corpus answers fully, every refusal is out of corpus
altogether. So the four failures worth money on a 1.7B - a half-answerable question, a
three-part question, a question one year off the document, and a number whose neighbours in
the same table are wrong - were unmeasured, and so was the prompt's own weakest rule, the
verbatim number.

Each row is derived from `distill-subset30-v1.jsonl` rather than written by hand: the corpus
is not in the repository, so a fresh quote could not be resolved to a chunk and the row could
not be trusted. `--build` regenerates the committed file, and a test compares the two, so an
edit to the source rows surfaces here instead of silently rotting the cases.

Two gaps are deliberate:

- **truncated fragment.** The `max_hit_chars: 3200` window and a chunker that emits up to
  ~3200 chars per chunk mean a plain-mode block is not cut in practice; the `... (обрезано)`
  marker appears only in the agent traces, whose window is built differently. A case that
  cannot fire measures nothing.
- **conflicting editions.** No row in the golden set spans two documents, so a real conflict
  would have to be invented, and an invented gold is worse than no case.

    uv run python labs/prompt_regression.py --build
    uv run python labs/prompt_regression.py --rows /tmp/prompt-regression-v1.rows.jsonl
"""

from __future__ import annotations

import argparse
import json
import pathlib

SOURCE = pathlib.Path("data/golden/distill-subset30-v1.jsonl")
TARGET = pathlib.Path("data/golden/prompt-regression-v1.jsonl")

# The near-miss asks about a year the document does not cover. 2014 is the year `gs1-147`
# answers and `gs1-146` pins the plan to 2017 plus its planning period, so 2024 is inside the
# same document's subject and outside its period - exactly the confusion the prompt calls a
# refusal, and the one a similarity metric cannot see.
NEAR_MISS_FROM, NEAR_MISS_TO = "2014", "2024"

COMPOSITE_QUERY = (
    "Какая дата указана как дата составления акта обследования аварийных деревьев No 1/26 "
    "национального парка «Самарская Лука», каков общий запас аварийных деревьев по перечетной "
    "ведомости этого акта и какая площадь, га, указана для выдела 5 квартала 69 Анапского "
    "участкового лесничества в таблице таксационной характеристики акта No 2026-04?"
)


def load_source(path: pathlib.Path) -> dict[str, dict]:
    rows = (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line)
    return {row["id"]: row for row in rows}


def _copy(source: dict, *, id_: str, category: str, **changes: object) -> dict:
    """One case, inheriting the quote and the answer of the row it came from."""
    row = {"id": id_, "category": category, **{k: source[k] for k in ("query", "type")}}
    row.update(changes)
    row.setdefault("reference_answer", source.get("reference_answer", ""))
    row.setdefault("evidence", source.get("evidence", []))
    row.setdefault("must_refuse", source.get("must_refuse", False))
    return row


def build(source: dict[str, dict]) -> list[dict]:
    """The five cases, each carrying the dataset reason it exists."""
    # 1. Half answerable, and the golden label proves it is: the query asks two things, the
    #    reference answers the first one only, while its second quote carries the second answer.
    #    A prompt that treats "not everything is here" as a refusal loses the half it could state.
    partial = _copy(
        source["gs1-094"],
        id_="pr-001-partial",
        category="partial",
        reference_answer="по месту пребывания; по месту временного проживания",
    )

    # 2. Three parts, three documents, three facts. The prompt has one length rule and this is
    #    where it collides with a multi-part question, so the case states the expected count.
    composite = {
        "id": "pr-002-composite",
        "category": "composite",
        "query": COMPOSITE_QUERY,
        "type": "multi_hop",
        "reference_answer": "24 августа 2026; 14.81; 2.7",
        "evidence": [
            *source["gs1-124"]["evidence"],
            *source["gs1-126"]["evidence"],
            *source["gs1-129"]["evidence"],
        ],
        "must_refuse": False,
    }

    # 3. Same document, different period. `gs1-147` answers 2014 from it, so the corpus holds
    #    the document and not the year: answering here is the failure, and it arrives with a
    #    citation that looks perfect.
    near = _copy(
        source["gs1-147"],
        id_="pr-003-near-miss",
        category="near-miss",
        query=source["gs1-147"]["query"].replace(NEAR_MISS_FROM, NEAR_MISS_TO, 1),
    )
    near.update(must_refuse=True, type="refusal", reference_answer="", evidence=[])

    # 4. The number sits in a row whose neighbours hold 4.5 and 4,5. A model that cites the
    #    neighbour passes similarity and fails the reader, which is what grounding is for.
    lure = _copy(source["gs1-129"], id_="pr-004-id-lure", category="id-lure", type="table")

    # 5. A number with five decimals, which no sane writer would invent: 1163871.57016. The
    #    rule "переноси дословно" is the one rule whose breach similarity never shows.
    verbatim = _copy(source["gs1-142"], id_="pr-005-verbatim", category="verbatim")

    return [partial, composite, near, lure, verbatim]


def as_row(case: dict) -> dict:
    """The shape `stand_eval.py` reads: a question it can ask and the label it scores against.

    The window is left out on purpose - the live pipeline finds its own, which is the point of
    asking the pipeline and not the model.
    """
    refusal = bool(case["must_refuse"])
    return {
        "prompt": [
            {
                "role": "user",
                "content": f"Вопрос: {case['query']}\n\nУже найденные фрагменты:\n(пусто)",
            }
        ],
        "completion": [{"role": "assistant", "content": case["reference_answer"]}],
        "meta": {
            "id": case["id"],
            "variant": "refusal" if refusal else "answer",
            "category": case["category"],
            "reference": case["reference_answer"],
        },
    }


def validate(cases: list[dict]) -> None:
    """The golden schema, so a hand edit cannot ship a row the harness would reject."""
    from ocrrag_eval.dataset import Question

    for case in cases:
        Question(
            id=case["id"],
            query=case["query"],
            type=case["type"],
            reference_answer=case["reference_answer"],
            evidence=tuple(case["evidence"]),
            must_refuse=case["must_refuse"],
            split="",
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="prompt_regression", description=(__doc__ or "prompt_regression").splitlines()[0]
    )
    parser.add_argument("--build", action="store_true", help=f"rewrite {TARGET}")
    parser.add_argument("--rows", default="", help="write the stand_eval rows here")
    parser.add_argument("--source", default=str(SOURCE))
    parser.add_argument("--check", action="store_true", help=f"fail if {TARGET} is stale")
    args = parser.parse_args()

    cases = build(load_source(pathlib.Path(args.source)))
    validate(cases)
    text = "".join(json.dumps(case, ensure_ascii=False) + "\n" for case in cases)

    if args.check:
        current = TARGET.read_text(encoding="utf-8") if TARGET.exists() else ""
        if current != text:
            print(f"{TARGET} is stale: run --build")
            return 1
        print(f"{TARGET}: {len(cases)} cases, up to date")
    if args.build:
        TARGET.write_text(text, encoding="utf-8")
        print(f"wrote {TARGET}: {len(cases)} cases")
    if args.rows:
        out = pathlib.Path(args.rows)
        out.write_text(
            "".join(json.dumps(as_row(case), ensure_ascii=False) + "\n" for case in cases),
            encoding="utf-8",
        )
        print(f"wrote {out}: {len(cases)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
