"""Score a trained sufficiency judge: AUC first, then the threshold it would actually serve at.

The training run reports `refusal_recall` and `over_decline` at 0.5, which is an arbitrary number
for a freshly fine-tuned single logit: at step 125 the judge called 89% of everything a refusal and
its AUC of 0.667 was the only number that meant anything. A threshold has to be chosen where the
product cares - on train, by balanced accuracy - and the test split is then reported once, at that
threshold and never re-picked.

Usage: python labs/sufficiency_eval.py <model_dir> <data_dir> [out.json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np


def load(split: Path) -> tuple[list[str], np.ndarray]:
    rows = [json.loads(line) for line in split.read_text(encoding="utf-8").splitlines()]
    return [r["text"] for r in rows], np.array([float(r["label"]) for r in rows])


def main() -> int:
    import torch
    from sklearn.metrics import roc_auc_score
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    model_dir = Path(sys.argv[1]).expanduser()
    data_dir = Path(sys.argv[2]).expanduser()
    out = Path(sys.argv[3]).expanduser() if len(sys.argv) > 3 else None

    # A `Trainer` checkpoint holds weights and optimizer state, not the tokenizer; only the final
    # `save_model` directory has one. Scoring a mid-training checkpoint must not need vocabulary
    # surgery, so the base's tokenizer is the fallback and it is the same vocabulary.
    try:
        tokenizer = AutoTokenizer.from_pretrained(str(model_dir))
    except (ValueError, OSError):
        tokenizer = AutoTokenizer.from_pretrained("sshalimov04/ru-reranker-edge-150m")
    model = AutoModelForSequenceClassification.from_pretrained(str(model_dir))
    model.eval()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(device)

    def score(texts: list[str]) -> np.ndarray:
        scores: list[np.ndarray] = []
        for i in range(0, len(texts), 8):
            batch = tokenizer(
                texts[i : i + 8],
                truncation=True,
                max_length=2048,
                padding=True,
                return_tensors="pt",
            ).to(device)
            with torch.no_grad():
                logits = model(**batch).logits.reshape(-1).float().cpu().numpy()
            scores.append(1.0 / (1.0 + np.exp(-logits)))
        return np.concatenate(scores)

    val_texts, val_labels = load(data_dir / "val.jsonl")
    test_texts, test_labels = load(data_dir / "test.jsonl")
    val_scores, test_scores = score(val_texts), score(test_texts)

    # Balanced accuracy, because the product's two errors are not equal and the splits are not
    # balanced either: 23% refusals in val, 41% in test.
    best = (0.5, -1.0)
    for thr in np.unique(np.round(val_scores, 4)):
        predicted = val_scores >= thr
        recall = predicted[val_labels == 1].mean() if (val_labels == 1).any() else 0.0
        specificity = (~predicted[val_labels == 0]).mean() if (val_labels == 0).any() else 0.0
        balanced = 0.5 * (recall + specificity)
        if balanced > best[1]:
            best = (float(thr), float(balanced))

    def report(scores: np.ndarray, labels: np.ndarray, thr: float) -> dict[str, float]:
        predicted = scores >= thr
        refused = labels == 1
        return {
            "threshold": thr,
            "auc": float(roc_auc_score(labels, scores)),
            "refusal_recall": float(predicted[refused].mean()) if refused.any() else 0.0,
            "over_decline": float(predicted[~refused].mean()) if (~refused).any() else 0.0,
        }

    result = {
        "val_at_0.5": report(val_scores, val_labels, 0.5),
        "val_at_threshold": report(val_scores, val_labels, best[0]),
        "val_threshold_balanced_accuracy": best[1],
        "test_at_0.5": report(test_scores, test_labels, 0.5),
        # Reported once, at the threshold val chose. Not re-picked on test.
        "test_at_threshold": report(test_scores, test_labels, best[0]),
    }
    print(json.dumps(result, indent=2))
    if out is not None:
        out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
