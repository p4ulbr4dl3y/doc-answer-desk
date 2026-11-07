"""Can the fact be found at all? The question the stand cannot answer about itself.

`fact_elsewhere=True` says the corpus holds the fact for a question. It does not say that the
retriever can surface it: `search_k` is 6, the reranker takes 40 candidates, and a chunk that no
query reaches is unreachable no matter how well the policy searches. When every answerable
question comes back as a refusal, there are two very different explanations - the policy gives up
too early, or the fact was never reachable - and only one of them is a model defect.

So this asks the environment directly, with query forms no model produced: the question as
written, its content words, the reference's own words, and the number from the reference. If no
form surfaces the fact, the row is unanswerable *for this window*, and `over_decline` counted it
against the model wrongly.

    python labs/deep_retrieval_oracle.py --rows /tmp/eval-q4km/val-stand.jsonl \
        --out /tmp/eval-q4km/oracle.jsonl
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

from deep_env_client import Env  # noqa: E402
from deep_fact import fact_in  # noqa: E402
from deep_rollout_eval import first_rows  # noqa: E402

STOP = frozenset(
    [
        "а",
        "без",
        "более",
        "бы",
        "был",
        "была",
        "были",
        "было",
        "быть",
        "в",
        "вам",
        "вас",
        "весь",
        "во",
        "вот",
        "все",
        "всего",
        "всех",
        "вы",
        "где",
        "да",
        "даже",
        "для",
        "до",
        "его",
        "ее",
        "если",
        "есть",
        "еще",
        "же",
        "за",
        "здесь",
        "и",
        "из",
        "или",
        "им",
        "их",
        "к",
        "как",
        "какая",
        "какие",
        "каков",
        "какой",
        "когда",
        "кто",
        "ли",
        "либо",
        "мне",
        "может",
        "мы",
        "на",
        "надо",
        "над",
        "не",
        "нет",
        "ни",
        "них",
        "но",
        "ну",
        "о",
        "об",
        "однако",
        "он",
        "она",
        "они",
        "оно",
        "от",
        "очень",
        "по",
        "под",
        "при",
        "про",
        "с",
        "со",
        "так",
        "также",
        "такой",
        "там",
        "те",
        "тем",
        "то",
        "того",
        "тоже",
        "той",
        "только",
        "том",
        "ты",
        "у",
        "уж",
        "уже",
        "хотя",
        "чего",
        "чей",
        "чем",
        "что",
        "чтобы",
        "чья",
        "эта",
        "эти",
        "это",
        "я",
    ]
)

WORD = re.compile(r"[\w.-]{3,}")


def forms(question: str, reference: str) -> list[list[str]]:
    """Four ways to say the same thing, none of them the model's own search."""
    words = [word for word in WORD.findall(question.casefold()) if word not in STOP]
    key = " ".join(words[:6]) or question
    ref_words = [word for word in WORD.findall(reference.casefold()) if word not in STOP][:6]
    numbers = re.findall(r"\d[\d ]*(?:[.,]\d+)?", reference)
    out = [[question], [key], [" ".join(ref_words) or key]]
    if numbers:
        out.append([" ".join(ref_words[:3] + numbers[:1]) or numbers[0]])
    return out


def main() -> None:
    parser = argparse.ArgumentParser(prog="deep_retrieval_oracle")
    parser.add_argument("--rows", required=True)
    parser.add_argument("--url", default="http://127.0.0.1:9101")
    parser.add_argument("--token-file", default="~/.cache/ocrrag/deep-trace/env.token")
    parser.add_argument("--out", default="/tmp/eval-q4km/oracle.jsonl")
    args = parser.parse_args()

    env = Env.from_file(args.url, args.token_file)
    rows = [
        row
        for row in first_rows(pathlib.Path(args.rows).expanduser())
        if row["meta"].get("fact_elsewhere")
    ]
    out = pathlib.Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    reachable = 0
    with out.open("w") as sink:
        for row in rows:
            meta = row["meta"]
            query = str(meta.get("query") or "")
            reference = str(meta.get("reference") or "")
            tried: list[dict] = []
            hit = False
            for batch in forms(query, reference):
                observation = env.call(batch, anchor=query)
                found = fact_in(observation.text, reference)
                tried.append({"queries": batch, "found": found, "ids": list(observation.ids[:3])})
                hit = hit or found
            reachable += int(hit)
            sink.write(
                json.dumps({"query": query, "reachable": hit, "tried": tried}, ensure_ascii=False)
                + "\n"
            )
            print(f"{'да ' if hit else 'НЕТ'} {query[:80]}", flush=True)
    print(json.dumps({"rows": len(rows), "reachable": reachable}, ensure_ascii=False))


if __name__ == "__main__":
    main()
