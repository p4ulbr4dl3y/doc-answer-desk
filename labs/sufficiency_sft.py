"""Fine-tune the sufficiency judge: "do these fragments answer this question?".

One binary decision, one model, taken *before* the generator writes anything. That is the difference
from every other refusal fix we measured: a grammar and a field order only reshape the verdict the
generator already has, and a judge on the generated text cannot see the error at all (AUC 0.672, the
same 17 of 45 the model finds), because a confident invention reads like a confident answer.

Starting point is the reranker the pipeline already ships, so the serving shape, the GGUF conversion
and the Metal flags are known quantities rather than new risk. Single logit + BCE keeps the head the
pretrained model came with instead of replacing it with a fresh two-way classifier on 1519 rows.

Reported metric is AUC on the held-out split, because the threshold is a product decision (how much
invention to trade for how many lost answers) and must not be tuned on the rows we report. The bar
was set before training: 0.85, against 0.689 for the generator's own inline verdict on the same 109
rows. Below it the judge is not worth a pipeline stage.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def load(path: Path) -> tuple[list[dict[str, object]], list[float]]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return rows, [float(row["label"]) for row in rows]


def main() -> int:
    import numpy as np
    import torch
    from sklearn.metrics import roc_auc_score
    from torch.utils.data import Dataset
    from transformers import (
        AutoModelForSequenceClassification,
        AutoTokenizer,
        Trainer,
        TrainingArguments,
    )

    data_dir = Path(sys.argv[1]).expanduser()
    out_dir = Path(sys.argv[2]).expanduser()
    base = sys.argv[3] if len(sys.argv) > 3 else "sshalimov04/ru-reranker-edge-150m"
    epochs = float(sys.argv[4]) if len(sys.argv) > 4 else 3.0
    max_len = int(sys.argv[5]) if len(sys.argv) > 5 else 3072

    tokenizer = AutoTokenizer.from_pretrained(base)
    train_rows, train_labels = load(data_dir / "train.jsonl")
    val_rows, val_labels = load(data_dir / "val.jsonl")
    test_rows, test_labels = load(data_dir / "test.jsonl")
    print(f"train {len(train_rows)} val {len(val_rows)} test {len(test_rows)} from {base}")

    class Pairs(Dataset):
        def __init__(self, rows: list[dict[str, object]], labels: list[float]) -> None:
            self.rows, self.labels = rows, labels

        def __len__(self) -> int:
            return len(self.rows)

        def __getitem__(self, index: int) -> dict[str, torch.Tensor]:
            encoded = tokenizer(
                str(self.rows[index]["text"]),
                truncation=True,
                max_length=max_len,
                padding="max_length",
            )
            item = {key: torch.tensor(value) for key, value in encoded.items()}
            item["labels"] = torch.tensor(self.labels[index], dtype=torch.float)
            return item

    # The head is one logit: BCE, not a two-way softmax, so the pretrained ranking head survives.
    model = AutoModelForSequenceClassification.from_pretrained(
        base, num_labels=1, trust_remote_code=True
    )

    def metrics(prediction) -> dict[str, float]:
        logits, labels = prediction
        scores = 1.0 / (1.0 + np.exp(-logits.reshape(-1)))
        auc = float(roc_auc_score(labels, scores))
        # The product question, answered at the threshold a refusal would use: how many inventions
        # are still invented, how many answers are lost.
        hits = scores >= 0.5
        refused_gold = labels == 1.0
        recall = float((hits & refused_gold).sum() / max(refused_gold.sum(), 1))
        over = float((hits & ~refused_gold).sum() / max((~refused_gold).sum(), 1))
        return {"auc": auc, "refusal_recall": recall, "over_decline": over}

    arguments = TrainingArguments(
        output_dir=str(out_dir / "trainer"),
        num_train_epochs=epochs,
        per_device_train_batch_size=8,
        per_device_eval_batch_size=8,
        gradient_accumulation_steps=2,
        learning_rate=2e-5,
        warmup_ratio=0.06,
        lr_scheduler_type="cosine",
        eval_strategy="epoch",
        save_strategy="epoch",
        save_total_limit=2,
        load_best_model_at_end=True,
        metric_for_best_model="auc",
        greater_is_better=True,
        logging_steps=20,
        report_to=[],
        fp16=torch.cuda.is_available(),
        dataloader_num_workers=2,
    )
    trainer = Trainer(
        model=model,
        args=arguments,
        train_dataset=Pairs(train_rows, train_labels),
        eval_dataset=Pairs(val_rows, val_labels),
        compute_metrics=metrics,
    )
    trainer.train()
    print(
        "val  ",
        {k: round(v, 3) for k, v in trainer.evaluate().items() if not k.startswith("eval_runtime")},
    )
    best = out_dir / "best"
    trainer.save_model(str(best))
    tokenizer.save_pretrained(str(best))
    # The test split is reported once, after everything is frozen: it exists to tell the truth about
    # the bar, not to choose an epoch or a threshold.
    test_metrics = trainer.evaluate(Pairs(test_rows, test_labels), metric_key_prefix="test")
    print("test ", {k: round(v, 3) for k, v in test_metrics.items() if k.startswith("test_")})
    (out_dir / "report.json").write_text(
        json.dumps({k: v for k, v in test_metrics.items()}, indent=2), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
