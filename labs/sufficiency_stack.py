"""Decide the refusal from per-fragment scores of the *untrained* reranker.

Measured, in order: the generator's own inline verdict 0.689 on the test rows, a TF-IDF judge on the
answer 0.672, the reranker's aggregate 0.685, and a fine-tuned cross-encoder over the eight-fragment
concatenation **0.539** - worse than the same base with its sign flipped (0.707), because a reranker
compares a query with one passage and was never shown eight stitched together.

So this keeps the pair shape the base was trained on and learns only the aggregation: five numbers
per row (max, mean, min, spread, count) and a logistic regression on 1519 rows. Nothing here needs a
GPU at serving time, which is the point - the customer runs CPU only.

Reported once, at a threshold chosen on val: AUC, refusal recall, over-decline.

Usage: python labs/sufficiency_stack.py <pairs_dir> <out.json>
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from collections import defaultdict
from pathlib import Path

import numpy as np

BASE = "sshalimov04/ru-reranker-edge-150m"


def load(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def score_pairs(rows: list[dict[str, object]]) -> np.ndarray:
    """Score through the served reranker when `RERANK_URL` is set, else through transformers.

    The served path is the one that matters: llama.cpp returns raw logits and `transformers` returns
    logits through a sigmoid, so the two are not interchangeable as numbers - only as an ordering.
    """
    url = os.environ.get("RERANK_URL")
    if url:
        return _score_over_http(url, rows)
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(BASE)
    model = AutoModelForSequenceClassification.from_pretrained(BASE)
    model.eval()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(device)
    texts = [str(row["text"]) for row in rows]
    scores: list[np.ndarray] = []
    for start in range(0, len(texts), 16):
        batch = tokenizer(
            texts[start : start + 16],
            truncation=True,
            max_length=1024,
            padding=True,
            return_tensors="pt",
        ).to(device)
        with torch.no_grad():
            logits = model(**batch).logits.reshape(-1).float().cpu().numpy()
        scores.append(1.0 / (1.0 + np.exp(-logits)))
    return np.concatenate(scores)


def _score_over_http(url: str, rows: list[dict[str, object]]) -> np.ndarray:
    scores: list[float] = []
    for row in rows:
        body = json.dumps(
            {
                "model": "ru-reranker-edge-150m",
                "query": str(row["question"]),
                "documents": [str(row["fragment"])],
            }
        ).encode()
        request = urllib.request.Request(
            f"{url.rstrip('/')}/v1/rerank",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.loads(response.read())
        results = payload.get("results") or []
        if not results:
            raise ValueError(f"no rerank result for {row.get('group')}")
        # Raw logit, not a probability: the logistic regression below learns the scale anyway.
        scores.append(float(results[0]["relevance_score"]))
    return np.array(scores)


def features(rows: list[dict[str, object]], scores: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    buckets: dict[str, list[float]] = defaultdict(list)
    labels: dict[str, float] = {}
    for row, score in zip(rows, scores, strict=True):
        key = str(row["group"])
        buckets[key].append(float(score))
        labels[key] = float(row["label"])  # type: ignore[arg-type]
    keys = sorted(buckets)
    matrix, targets = [], []
    for key in keys:
        values = np.array(sorted(buckets[key], reverse=True))
        # No count feature: "how many fragments came back" is a retriever property, and a judge that
        # reads it learns nothing about the documents and everything about the query's luck.
        matrix.append(
            [
                values[0],
                values.mean(),
                values.min(),
                values[0] - (values[1] if len(values) > 1 else 0.0),
                values.std() if len(values) > 1 else 0.0,
            ]
        )
        targets.append(labels[key])
    return np.array(matrix), np.array(targets)


def main() -> int:
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    pairs_dir = Path(sys.argv[1]).expanduser()
    out = Path(sys.argv[2]).expanduser() if len(sys.argv) > 2 else None

    splits = {}
    for split in ("train", "val", "test"):
        rows = load(pairs_dir / f"{split}.jsonl")
        splits[split] = features(rows, score_pairs(rows))

    (train_x, train_y), (val_x, val_y), (test_x, test_y) = (
        splits["train"],
        splits["val"],
        splits["test"],
    )
    model = make_pipeline(
        StandardScaler(), LogisticRegression(class_weight="balanced", C=1.0, max_iter=2000)
    )
    model.fit(train_x, train_y)

    def report(scores: np.ndarray, labels: np.ndarray, threshold: float) -> dict[str, float]:
        predicted = scores >= threshold
        refused = labels == 1
        return {
            "threshold": float(threshold),
            "auc": float(roc_auc_score(labels, scores)),
            "refusal_recall": float(predicted[refused].mean()) if refused.any() else 0.0,
            "over_decline": float(predicted[~refused].mean()) if (~refused).any() else 0.0,
        }

    val_scores = model.predict_proba(val_x)[:, 1]
    test_scores = model.predict_proba(test_x)[:, 1]
    # The stacker before it learns anything: one sign flip of the base's own top score.
    flipped_test = -test_x[:, 0]

    best = (0.5, -1.0)
    for threshold in np.unique(np.round(val_scores, 3)):
        candidate = report(val_scores, val_y, threshold)
        balanced = 0.5 * (candidate["refusal_recall"] + 1.0 - candidate["over_decline"])
        if balanced > best[1]:
            best = (float(threshold), float(balanced))

    result = {
        "base_flipped_test": {
            "auc": float(roc_auc_score(test_y, flipped_test)),
        },
        "val": report(val_scores, val_y, best[0]),
        "test_at_threshold": report(test_scores, test_y, best[0]),
        "val_balanced_accuracy": best[1],
        "coefficients": dict(
            zip(
                ["max", "mean", "min", "margin_top2", "spread"],
                [round(float(w), 3) for w in model[-1].coef_[0]],  # type: ignore[attr-defined]
                strict=True,
            )
        ),
    }
    print(json.dumps(result, indent=2))
    if out is not None:
        out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
