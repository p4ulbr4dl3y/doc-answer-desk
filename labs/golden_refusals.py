"""How far are refusal questions from the corpus text?

A refusal is a question the corpus must not answer. The machine cannot prove absence of
meaning, but it can check the cheapest necessary condition from the v0 rules: the topic words
of a refusal should not be in the corpus at all. This prints, per refusal, how many of its
content words are absent - a row with none is not automatically wrong (the words may exist
while the fact does not), but it is the row a human should read first.

Usage:
    uv run python labs/golden_refusals.py \
        --rows /tmp/opencode/golden-v1/parts/part-refusals.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from corpus_io import read_corpus

WORD = re.compile(r"[а-яёa-z]{4,}", re.IGNORECASE)
SPACE = re.compile(r"\s+")
# Words that carry no topic: they occur in any question and in every document.
STOP = frozenset(
    [
        "какой",
        "какая",
        "какие",
        "каков",
        "какова",
        "какое",
        "сколько",
        "чем",
        "чего",
        "кого",
        "кому",
        "когда",
        "почему",
        "зачем",
        "который",
        "которая",
        "которые",
        "которых",
        "которое",
        "этом",
        "эта",
        "эти",
        "этот",
        "всего",
        "более",
        "менее",
        "может",
        "можно",
        "нужен",
        "нужна",
        "нужно",
        "есть",
        "был",
        "была",
        "были",
        "было",
        "будет",
        "будут",
        "чтобы",
        "также",
        "только",
        "кроме",
        "через",
        "после",
        "перед",
        "между",
        "либо",
        "если",
        "тогда",
        "теперь",
        "сейчас",
        "является",
        "являются",
        "согласно",
        "соответствии",
        "помощью",
        "название",
        "назовите",
        "укажите",
        "приведите",
        "опишите",
        "документ",
        "документе",
        "документа",
        "документах",
        "корпус",
        "корпусе",
        "организация",
        "организации",
        "компания",
        "компании",
        "сотрудник",
        "сотрудников",
        "работник",
        "работников",
        "человек",
        "людей",
    ]
)


def squash(text: str) -> str:
    return SPACE.sub(" ", text).strip()


def content_words(text: str) -> set[str]:
    return {word for word in WORD.findall(text.lower()) if word not in STOP}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", default="/tmp/opencode/golden-v1/parts/part-refusals.jsonl")
    parser.add_argument("--corpus", default=str(Path.home() / "work/corpus/distill-ocr/subset30"))
    parser.add_argument("--json", default="/tmp/opencode/golden-v1/refusals-distance.json")
    args = parser.parse_args()

    documents, _ = read_corpus(Path(args.corpus))
    corpus_text = " ".join(
        squash(block.text)
        for document in documents
        for page in document.pages
        for block in page.blocks
    ).lower()
    corpus_words = set(WORD.findall(corpus_text))
    print(f"corpus words: {len(corpus_words)}")

    rows = [
        json.loads(line)
        for line in Path(args.rows).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    report = []
    buckets: Counter[int] = Counter()
    for row in rows:
        words = content_words(str(row["query"]))
        absent = sorted(words - corpus_words)
        present = sorted(words & corpus_words)
        buckets[len(absent)] += 1
        report.append(
            {
                "id": row["id"],
                "query": row["query"],
                "content_words": len(words),
                "absent": absent,
                "present": present,
            }
        )

    report.sort(key=lambda item: (len(item["absent"]), item["id"]))
    Path(args.json).write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    print(f"absent-word buckets: {dict(sorted(buckets.items()))}")
    weak = [item for item in report if len(item["absent"]) <= 1]
    print(f"rows with <=1 absent content word: {len(weak)}")
    for item in weak:
        print(f"  {item['id']:8} absent={item['absent']} present={item['present']}")
    print(f"written: {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
