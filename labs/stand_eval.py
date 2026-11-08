"""Ask two live stands the same golden questions and put the answers side by side.

`lfm3_eval.py` scores one served model against the dataset's own window: the fragments come
from the row, so the retrieval stage is taken on faith. This script asks the *pipeline* -
`POST /ask` on a running `ocrrag-api` - so the number includes retrieval, reranking, the
prompt the plugin actually sends and the verdict it actually reads. That is the comparison
the adapter has to win: the same question, the same corpus, two answerers.

Rows come from the export test split (`plain-v1-trl-tok*/test.jsonl`). Only two fields are
used: the question, pulled back out of the user message, and the gold `variant` that says
whether the corpus answers it at all. The dataset window is deliberately ignored - the live
pipeline finds its own.

    python labs/stand_eval.py \
        --rows ~/.cache/ocrrag/sft/dataset/plain-v1-trl-tok3/test.jsonl \
        --endpoint http://127.0.0.1:8000 --label deepseek \
        --out ~/.cache/ocrrag/eval/stand-deepseek.jsonl

Rows are appended and skipped on re-run: a stand that dies costs one resume, not a run.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import statistics
import time
from difflib import SequenceMatcher

import httpx

# Single source for "what counts as a fact": the adapter report reads the same function, so a
# number means the same thing on both sides of the comparison this script exists to make.
from facts import number_recall

QUESTION = re.compile(r"^Вопрос:\s*(.+)$", re.MULTILINE)
# A refusal variant is a question the corpus cannot answer: 25 refusals plus 4 positives
# that the first pass refused and the judge later called answerable stay answerable.
REFUSING = {"refusal"}


def question_of(prompt: list[dict[str, str]]) -> str:
    for message in reversed(prompt):
        if message["role"] != "user":
            continue
        found = QUESTION.search(message["content"])
        if found:
            return found.group(1).strip()
    raise ValueError("no question in the row")


def similarity(gold: str, answer: str) -> float:
    return SequenceMatcher(None, gold.lower(), answer.lower()).ratio()


# The number metrics live in `facts.py`: the adapter report and the live stand must agree on what a
# fact is, and two implementations would not. Re-exported here because the records on disk already
# carry `number_recall` and the readers of those files import it from this module.


def percentile(values: list[float], share: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = min(len(ordered) - 1, round(share * (len(ordered) - 1)))
    return ordered[position]


def ask(
    client: httpx.Client,
    endpoint: str,
    query: str,
    timeout: float,
    escalation: str = "off",
    window: dict[str, int] | None = None,
) -> dict:
    started = time.perf_counter()
    body: dict[str, object] = {"query": query}
    if escalation != "off":
        body["escalation"] = escalation
    # A narrow window is how the escalation path is reached at all on this corpus: a healthy
    # first pass answers the question, so `auto` never fires and the second answerer is never
    # measured. `k=1` makes the first pass fail the way a bad retrieval fails.
    body.update(window or {})
    response = client.post(f"{endpoint}/ask", json=body, timeout=timeout)
    elapsed = time.perf_counter() - started
    response.raise_for_status()
    body = response.json()
    if "error" in body:
        raise RuntimeError(f"pipeline error: {body['error']}")
    answer = body["answer"]
    # The second pass is the thing under test when it is on: an answered escalation and an
    # answered first pass look identical in `text` alone, and the cost is a second model call.
    escalation_info = answer.get("escalation") or {}
    return {
        "seconds": round(elapsed, 2),
        "text": answer["text"],
        "refused": bool(answer["refused"]),
        "citations": [item["chunk_id"] for item in answer["citations"]],
        "attrs": answer["attrs"],
        "escalated": escalation_info.get("outcome") or "none",
        "escalation_seconds": escalation_info.get("seconds") or 0.0,
        "finished_by": escalation_info.get("answerer") or "primary",
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="stand_eval", description=__doc__.splitlines()[0])
    parser.add_argument("--rows", required=True, help="test.jsonl from lfm3_export")
    parser.add_argument("--endpoint", required=True, help="ocrrag-api base url, e.g. :8000")
    parser.add_argument("--label", required=True, help="what to call this answerer in the report")
    parser.add_argument("--out", required=True, help="jsonl sink, appended and resumed")
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument(
        "--k",
        type=int,
        default=0,
        help="search window for the first pass; 0 keeps the pipeline's own (min is 1)",
    )
    parser.add_argument(
        "--escalation",
        default="off",
        choices=("off", "auto"),
        help="auto lets the pipeline's second answerer run when the first one refused",
    )
    args = parser.parse_args()

    rows = [json.loads(line) for line in pathlib.Path(args.rows).read_text().splitlines() if line]
    if args.limit:
        rows = rows[: args.limit]
    sink = pathlib.Path(args.out)
    sink.parent.mkdir(parents=True, exist_ok=True)
    done: dict[str, dict] = {}
    if sink.exists():
        for line in sink.read_text().splitlines():
            if line:
                record = json.loads(line)
                done[record["key"]] = record

    with httpx.Client() as client, sink.open("a") as out:
        for index, row in enumerate(rows, 1):
            key = f"{row['meta']['id']}:{row['meta']['variant']}"
            if key in done:
                continue
            query = question_of(row["prompt"])
            gold = row["meta"].get("reference") or ""
            try:
                window = {"k": args.k} if args.k else None
                got = ask(client, args.endpoint, query, args.timeout, args.escalation, window)
            except (httpx.HTTPError, RuntimeError) as error:
                record = {
                    "key": key,
                    "error": str(error),
                    "variant": row["meta"]["variant"],
                    "category": row["meta"].get("category") or "unlabelled",
                }
                print(f"[{index}/{len(rows)}] {key} FAILED: {error}", flush=True)
            else:
                record = {
                    "key": key,
                    "id": row["meta"]["id"],
                    "variant": row["meta"]["variant"],
                    "category": row["meta"].get("category") or "unlabelled",
                    "query": query,
                    "gold": gold,
                    **got,
                }
                if gold:
                    record["similarity"] = round(similarity(gold, got["text"]), 3)
                    recall = number_recall(gold, got["text"], got.get("query") or "")
                    if recall is not None:
                        record["number_recall"] = round(recall, 3)
                print(
                    f"[{index}/{len(rows)}] {key} {got['seconds']}s "
                    f"refused={got['refused']} cites={len(got['citations'])}",
                    flush=True,
                )
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            out.flush()
            done[key] = record

    return report(args.label, list(done.values()))


def report(label: str, records: list[dict]) -> int:
    failed = [record for record in records if "error" in record]
    good = [record for record in records if "error" not in record]
    answerable = [record for record in good if record["variant"] not in REFUSING]
    refusing = [record for record in good if record["variant"] in REFUSING]
    seconds = [record["seconds"] for record in good]
    similarity = [record["similarity"] for record in good if "similarity" in record]
    cost = sum(float(record["attrs"].get("cost_usd") or 0) for record in good)
    list_cost = sum(float(record["attrs"].get("list_cost_usd") or 0) for record in good)
    over_decline = [record for record in answerable if record["refused"]]
    empty_silent = [record for record in refusing if not record["refused"]]
    cited = [record for record in answerable if record["citations"]]

    rescued = [record for record in answerable if record.get("escalated") == "answered"]
    print(f"\n== {label}: {len(good)} rows, {len(failed)} failed")
    if any(record.get("escalated") not in (None, "none") for record in good):
        print(
            f"  escalation        answered {len(rescued)}/{len(over_decline)}"
            f"  still refused {sum(1 for r in refusing if r.get('escalated') == 'refused')}"
        )
    print(f"  over-decline      {len(over_decline)}/{len(answerable)}")
    print(f"  refused correctly {len(refusing) - len(empty_silent)}/{len(refusing)}")
    print(f"  answered with cites {len(cited)}/{len(answerable)}")
    print(f"  similarity        mean {statistics.mean(similarity):.3f}" if similarity else "")
    print(f"  p50 {percentile(seconds, 0.5):.1f}s  p95 {percentile(seconds, 0.95):.1f}s")
    print(f"  cost ${cost:.4f} (list ${list_cost:.4f})")
    recall = [r["number_recall"] for r in good if r.get("number_recall") is not None]
    if recall:
        exact = sum(1 for value in recall if value == 1.0)
        print(
            f"  number recall     mean {statistics.mean(recall):.3f}, exact {exact}/{len(recall)}"
        )
    _by_category(good)
    return 0 if not failed else 1


def _by_category(records: list[dict]) -> None:
    """The slice is the point: a dataset added for tables must show up in `table-cell`."""
    groups: dict[str, list[dict]] = {}
    for record in records:
        groups.setdefault(record.get("category") or "unlabelled", []).append(record)
    if len(groups) < 2:
        return
    print("  category            rows  refused  cites  similar  nrecall   p50")
    for name in sorted(groups):
        group = groups[name]
        answerable = [record for record in group if record["variant"] not in REFUSING]
        sim = [record["similarity"] for record in group if "similarity" in record]
        recall = [record["number_recall"] for record in group if record.get("number_recall")]
        cells = [
            f"{len(group):5d}",
            f"{sum(1 for record in answerable if record['refused']):8d}",
            f"{sum(1 for record in answerable if record['citations']):6d}",
            f"{statistics.mean(sim):8.3f}" if sim else "       -",
            f"{statistics.mean(recall):8.3f}" if recall else "       -",
            f"{percentile([record['seconds'] for record in group], 0.5):5.1f}s",
        ]
        print(f"  {name:19s} " + " ".join(cells))


if __name__ == "__main__":
    raise SystemExit(main())
