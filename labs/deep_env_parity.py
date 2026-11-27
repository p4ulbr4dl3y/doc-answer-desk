"""Ask two stands the same questions and compare the answers.

Moving the retrieval environment off the serving box is only safe if it answers the same way.
Two failures hide well: a store that returns the same top hit and a different second one (a
different index, a different `k`), and a reranker on another build that swaps near-ties. Both
look fine in a row or two and move the reward under the trainer.

So: same questions, same tool, and compare what the policy would see - the hit ids in order and
the text of the window, character by character. A difference in ids is a ranking difference; a
difference in text with the same ids is a formatting difference; both are stop signals until
explained.

    python labs/deep_env_parity.py --a http://127.0.0.1:9101 --b https://box.trycloudflare.com \
        --token-file env.token --rows val.jsonl --limit 30
"""

from __future__ import annotations

import argparse
import json
import pathlib
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))


def questions(path: pathlib.Path, limit: int) -> list[str]:
    seen: list[str] = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        text = next((m["content"] for m in row["prompt"] if m.get("role") == "user"), "")
        # The user turn carries the question and the previous attempt in one message; the tool
        # takes a query of at most 512 characters, so the question is the first line.
        text = text.strip().split("\n")[0].removeprefix("Вопрос:").strip()[:512]
        if text and text not in seen:
            seen.append(text)
        if len(seen) >= limit:
            break
    return seen


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--a", required=True, help="the served stand")
    parser.add_argument("--b", required=True, help="the stand that must match it")
    parser.add_argument("--token-file", required=True)
    parser.add_argument("--rows", required=True)
    parser.add_argument("--limit", type=int, default=30)
    args = parser.parse_args()

    from deep_env_client import Env

    token = pathlib.Path(args.token_file).expanduser().read_text().strip()
    left, right = Env(args.a, token), Env(args.b, token)

    ids_equal = text_equal = 0
    rows, seconds = [], [[], []]
    for question in questions(pathlib.Path(args.rows).expanduser(), args.limit):
        first = left.call([question])
        second = right.call([question])
        same_ids = first.ids == second.ids
        same_text = first.text == second.text
        ids_equal += same_ids
        text_equal += same_text
        seconds[0].append(first.seconds)
        seconds[1].append(second.seconds)
        rows.append(
            {
                "question": question[:70],
                "ids_equal": same_ids,
                "text_equal": same_text,
                "a": list(first.ids),
                "b": list(second.ids),
                "a_seconds": round(first.seconds, 1),
                "b_seconds": round(second.seconds, 1),
            }
        )

    report = {
        "rows": len(rows),
        "ids_equal": ids_equal,
        "text_equal": text_equal,
        "median_seconds_a": round(statistics.median(seconds[0]), 1) if seconds[0] else None,
        "median_seconds_b": round(statistics.median(seconds[1]), 1) if seconds[1] else None,
    }
    print(json.dumps(report, ensure_ascii=False))
    for row in rows:
        if not row["ids_equal"]:
            print(json.dumps(row, ensure_ascii=False)[:400])
    return 0 if rows and ids_equal == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
