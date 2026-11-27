"""Can the score we already compute tell "no data here" from "here it is"?

The generator is asked for two things at once: write the answer and decide whether the fragments
hold one. On LFM3 v3 over the 109-row test split it does the first well and the second badly -
0 of 64 wrong refusals when data is present, but only 17 of 45 when it is absent, so 28 of 45
empty-data questions got a confident invention. Reordering the JSON fields made it worse (8 of 14
against 10 of 14), a grammar buys the shape and not the judgement, and a classifier trained on the
*answer text* cannot see the error at all: AUC 0.672, the same 17 of 45, because the model's wrong
answers read exactly like its right ones.

What is different before the generation is the retrieval evidence, and the reranker already scores
it on every search. This probe asks whether `ru-reranker-edge-150m` - the model the pipeline already
runs - separates the two cases, so that a refusal could be a threshold on a number we already have
instead of an extra artefact and an extra training run.

Nothing here ships: an AUC is evidence that a signal exists, not a calibrated threshold. A threshold
has to be picked on the train split, and this probe deliberately reports only the threshold-free
number so that the choice cannot be made up after seeing the test rows.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from prompt_parts import split_hits


def judge(url: str, question: str, fragments: list[str]) -> list[float]:
    import httpx

    reply = httpx.post(
        f"{url.rstrip('/')}/v1/rerank",
        json={"query": question, "documents": fragments, "top_n": len(fragments)},
        timeout=600.0,
    )
    reply.raise_for_status()
    return [float(item["relevance_score"]) for item in reply.json()["results"]]


def aggregates(scores: list[float]) -> dict[str, float]:
    ordered = sorted(scores, reverse=True)
    top3 = ordered[:3] or [0.0]
    return {
        "max": ordered[0] if ordered else 0.0,
        "top3_mean": sum(top3) / len(top3),
        "all_mean": sum(ordered) / len(ordered) if ordered else 0.0,
        "margin": (ordered[0] - ordered[len(ordered) // 2]) if ordered else 0.0,
    }


def main() -> int:
    from sklearn.metrics import roc_auc_score

    rows_path = Path(sys.argv[1]).expanduser()
    url = sys.argv[2]
    cache_path = Path(sys.argv[3]).expanduser()
    cached: dict[str, dict[str, float]] = {}
    if cache_path.exists():
        for line in cache_path.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            cached[record["key"]] = record["scores"]

    collected: list[tuple[dict[str, float], int]] = []
    with cache_path.open("a", encoding="utf-8") as sink:
        for line in rows_path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            meta = row["meta"]
            key = f"{meta['id']}:{meta['variant']}"
            gold = int(meta["variant"] == "refusal")
            if key not in cached:
                question, fragments = split_hits(row["prompt"])
                if not fragments:
                    continue
                cached[key] = aggregates(judge(url, question, fragments))
                sink.write(json.dumps({"key": key, "gold": gold, "scores": cached[key]}) + "\n")
                sink.flush()
            collected.append((cached[key], gold))

    labels = [gold for _, gold in collected]
    refusals = sum(labels)
    positives = len(labels) - refusals
    print(f"{len(labels)} rows, {refusals} refusals, {positives} answerable")
    for name in ("max", "top3_mean", "all_mean", "margin"):
        scores = [agg[name] for agg, _ in collected]
        auc = roc_auc_score(labels, scores)
        # 1.0 means "higher score = more likely to have an answer"; the judge will be inverted.
        direction = "answer-high" if auc >= 0.5 else "refusal-high"
        print(f"  {name:10} auc={max(auc, 1 - auc):.3f} ({direction}, raw {auc:.3f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
