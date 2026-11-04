"""Can the embedding model we already run carry the refusal head?

Two ways to hang a classifier on `ai-sage/Giga-Embeddings-instruct-480M-0826` (a bidirectional
Qwen3: 28 layers, hidden 1024, 8192 tokens), and they differ by what they cost at serving time:

* **dual** — the head reads vectors that already exist. The question vector is computed on every
  search anyway, the fragment vectors sit in pgvector, so eight cosines cost nothing at all. This is
  the only variant that could ship to a CPU-only customer for free.
* **joint** — the question and all eight fragments are encoded as one 2k-token sequence and the head
  reads the pooled vector. This one *sees* the pair, and it costs one extra forward pass per query.

The bar is the same one the sufficiency judge failed: AUC >= 0.85 on the 109 test rows, against a
floor of 0.694 for the reranker's flipped top score. Test is reported once, after the threshold and
the regularisation strength were chosen on val.

Usage: python labs/giga_refusal_probe.py <pairs_dir> <out.json>
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

MODEL = "ai-sage/Giga-Embeddings-instruct-480M-0826"
# Copied verbatim from `plugin-embed-llamacpp`: the instruction goes to the query only, and a probe
# that embeds the question differently from the service measures a model the product never runs.
INSTRUCTION = "Instruct: Найди фрагмент документа, отвечающий на вопрос пользователя\nQuery: "


def load(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class Encoder:
    def __init__(self) -> None:
        import torch
        from transformers import AutoModel, AutoTokenizer

        self.torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(MODEL, trust_remote_code=True)
        self.model = AutoModel.from_pretrained(MODEL, trust_remote_code=True)
        self.model.eval()
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model.to(self.device)

    def encode(self, texts: list[str], batch: int = 8, max_len: int = 2048) -> np.ndarray:
        torch = self.torch
        chunks: list[np.ndarray] = []
        for start in range(0, len(texts), batch):
            encoded = self.tokenizer(
                texts[start : start + batch],
                truncation=True,
                max_length=max_len,
                padding=True,
                return_tensors="pt",
            ).to(self.device)
            with torch.no_grad():
                hidden = self.model(**encoded).last_hidden_state
            mask = encoded["attention_mask"].unsqueeze(-1).to(hidden.dtype)
            pooled = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-6)
            pooled = torch.nn.functional.normalize(pooled, dim=-1)
            chunks.append(pooled.float().cpu().numpy())
        return np.concatenate(chunks)


def group_features(
    rows: list[dict[str, object]], scores: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    buckets: dict[str, list[float]] = defaultdict(list)
    labels: dict[str, float] = {}
    for row, score in zip(rows, scores, strict=True):
        buckets[str(row["group"])].append(float(score))
        labels[str(row["group"])] = float(row["label"])  # type: ignore[arg-type]
    matrix, targets = [], []
    for key in sorted(buckets):
        values = np.array(sorted(buckets[key], reverse=True))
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


def fit_and_report(
    name: str,
    splits: dict[str, tuple[np.ndarray, np.ndarray]],
    make_model,
) -> dict[str, object]:
    from sklearn.metrics import roc_auc_score

    train_x, train_y = splits["train"]
    val_x, val_y = splits["val"]
    test_x, test_y = splits["test"]

    best = (None, -1.0, 0.0)
    for c in (0.01, 0.03, 0.1, 0.3, 1.0, 3.0):
        model = make_model(c)
        model.fit(train_x, train_y)
        val_scores = model.predict_proba(val_x)[:, 1]
        auc = float(roc_auc_score(val_y, val_scores))
        if auc > best[1]:
            best = (model, auc, c)
    model, val_auc, c = best
    val_scores = model.predict_proba(val_x)[:, 1]
    test_scores = model.predict_proba(test_x)[:, 1]

    threshold, balanced = 0.5, -1.0
    for candidate in np.unique(np.round(val_scores, 3)):
        predicted = val_scores >= candidate
        recall = predicted[val_y == 1].mean() if (val_y == 1).any() else 0.0
        specificity = (~predicted[val_y == 0]).mean() if (val_y == 0).any() else 0.0
        if 0.5 * (recall + specificity) > balanced:
            threshold, balanced = float(candidate), float(0.5 * (recall + specificity))

    predicted = test_scores >= threshold
    refused = test_y == 1
    print(
        f"{name}: val auc {val_auc:.3f} (C={c}) | test auc "
        f"{roc_auc_score(test_y, test_scores):.3f} recall {predicted[refused].mean():.2f} "
        f"over_decline {predicted[~refused].mean():.2f} at threshold {threshold:.3f}"
    )
    return {
        "val_auc": val_auc,
        "test_auc": float(roc_auc_score(test_y, test_scores)),
        "threshold": threshold,
        "test_refusal_recall": float(predicted[refused].mean()),
        "test_over_decline": float(predicted[~refused].mean()),
        "C": c,
    }


def main() -> int:
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    pairs_dir = Path(sys.argv[1]).expanduser()
    out = Path(sys.argv[2]).expanduser() if len(sys.argv) > 2 else None
    splits = {split: load(pairs_dir / f"{split}.jsonl") for split in ("train", "val", "test")}

    encoder = Encoder()

    def cosine(rows: list[dict[str, object]]) -> np.ndarray:
        questions = [f"{INSTRUCTION}{row['question']}" for row in rows]
        fragments = [str(row["fragment"]) for row in rows]
        question_vectors = encoder.encode(questions, max_len=256)
        fragment_vectors = encoder.encode(fragments, max_len=512)
        # Cosine of the two normalised vectors; the head learns how to combine them, not the base.
        return (question_vectors * fragment_vectors).sum(-1)

    dual = {split: group_features(rows, cosine(rows)) for split, rows in splits.items()}
    results: dict[str, object] = {}
    results["dual"] = fit_and_report(
        "dual (8 cosines + aggregates)",
        dual,
        lambda c: make_pipeline(
            StandardScaler(), LogisticRegression(C=c, class_weight="balanced", max_iter=3000)
        ),
    )

    def joint(rows: list[dict[str, object]]) -> tuple[np.ndarray, np.ndarray]:
        # One sequence per row: the same text the SFT prompt shows, encoded jointly.
        questions: dict[str, str] = {}
        joined: dict[str, list[str]] = defaultdict(list)
        labels: dict[str, float] = {}
        for row in rows:
            key = str(row["group"])
            questions[key] = str(row["question"])
            joined[key].append(str(row["fragment"]))
            labels[key] = float(row["label"])  # type: ignore[arg-type]
        keys = sorted(joined)
        texts = [f"{INSTRUCTION}{questions[key]}\n\n" + "\n\n".join(joined[key]) for key in keys]
        vectors = encoder.encode(texts, batch=4, max_len=2048)
        return vectors, np.array([labels[key] for key in keys])

    joint_splits = {split: joint(rows) for split, rows in splits.items()}
    results["joint"] = fit_and_report(
        "joint (one 2k-token sequence)",
        joint_splits,
        lambda c: make_pipeline(
            StandardScaler(), LogisticRegression(C=c, class_weight="balanced", max_iter=3000)
        ),
    )

    test_rows = splits["test"]
    cosine_test = (lambda: group_features(test_rows, cosine(test_rows))[0])()
    from sklearn.metrics import roc_auc_score

    test_y = group_features(test_rows, cosine(test_rows))[1]
    results["dual_flipped_top_cosine"] = {
        "test_auc": float(roc_auc_score(test_y, -cosine_test[:, 0])),
    }
    print(json.dumps(results, indent=2))
    if out is not None:
        out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
