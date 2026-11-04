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
import os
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
        AutoConfig,
        AutoModelForSequenceClassification,
        AutoTokenizer,
        Trainer,
        TrainingArguments,
    )

    data_dir = Path(sys.argv[1]).expanduser()
    out_dir = Path(sys.argv[2]).expanduser()
    base = sys.argv[3] if len(sys.argv) > 3 else "sshalimov04/ru-reranker-edge-150m"
    epochs = float(sys.argv[4]) if len(sys.argv) > 4 else 3.0
    # 2048 covers 99% of the rows (p50 665, p99 2017 tokens); 3072 is the max and it does not fit a
    # T4 in fp32. Truncation cuts the tails of the *last* fragments, not whole fragments, so a row
    # cannot turn into "no data" because its evidence was dropped rather than shortened.
    max_len = int(sys.argv[5]) if len(sys.argv) > 5 else 2048
    # ModernBERT is documented as not trainable in fp16 (its RoPE path overflows): T4 has no bf16,
    # so the default is fp32 and a run that looks slow and correct beats a run that is fast and NaN.
    precision = sys.argv[6] if len(sys.argv) > 6 else "fp32"
    # A smoke run must exercise *this* script, not a copy of its idea: `SUFFICIENCY_MAX_STEPS=20`
    # trains twenty steps through the same path, which is the only kind of rehearsal that has ever
    # caught anything here (the last one checked tokens instead of the target's shape).
    max_steps = int(os.environ.get("SUFFICIENCY_MAX_STEPS", "-1"))
    # Per-epoch evaluation shows three numbers at the end of three hours of waiting; per-25-step
    # evaluation answers "does this clear the bar" at minute thirty, while the answer is still worth
    # acting on. Overridable so the smoke run stays a smoke run.
    every = int(os.environ.get("SUFFICIENCY_EVAL_STEPS", "25"))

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
            # One logit means one label *per example*, shaped (1,): BCE compares tensors, and a
            # scalar label against a `[batch, 1]` logit is a shape error, not a broadcasting hint.
            item["labels"] = torch.tensor([self.labels[index]], dtype=torch.float)
            return item

    # The head is one logit and must train with BCE, and the config name for that is
    # `multi_label_classification`: with `single_label_classification` and `num_labels == 1` the
    # resolver picks CrossEntropy over a single class, which dies on float labels
    # ("nll_loss_forward_reduce_cuda_kernel_2d_index not implemented for 'Float'"). The smoke run is
    # how that was found instead of forty minutes into a paid GPU.
    config = AutoConfig.from_pretrained(base, trust_remote_code=True)
    config.problem_type = "multi_label_classification"
    config.num_labels = 1
    model = AutoModelForSequenceClassification.from_pretrained(
        base, config=config, trust_remote_code=True
    )
    loss_fn = getattr(model, "loss_function", None)
    print("loss:", getattr(loss_fn, "__qualname__", repr(loss_fn)))

    def metrics(prediction) -> dict[str, float]:
        logits, labels = prediction
        scores = 1.0 / (1.0 + np.exp(-np.asarray(logits).reshape(-1)))
        labels = np.asarray(labels).reshape(-1)
        auc = float(roc_auc_score(labels, scores))
        # The product question, answered at the threshold a refusal would use: how many inventions
        # are still invented, how many answers are lost.
        hits = scores >= 0.5
        refused_gold = labels == 1.0
        recall = float((hits & refused_gold).sum() / max(refused_gold.sum(), 1))
        over = float((hits & ~refused_gold).sum() / max((~refused_gold).sum(), 1))
        return {"auc": auc, "refusal_recall": recall, "over_decline": over}

    # The baseline first: a metric without a baseline is not a result, and the untrained reranker on
    # the same inputs is the honest floor the fine-tune has to clear.
    def scores_for(rows: list[dict[str, object]]) -> np.ndarray:
        import numpy as _np

        trainer_ = Trainer(model=model)
        # transformers 5 dropped `batch_size` from `predict`; the eval batch size comes from args.
        out = trainer_.predict(Pairs(rows, [0.0] * len(rows)))
        return 1.0 / (1.0 + _np.exp(-out.predictions.reshape(-1)))

    for split, (rows_, labels_) in {
        "val": (val_rows, val_labels),
        "test": (test_rows, test_labels),
    }.items():
        print(f"base {split} auc(untrained): {roc_auc_score(labels_, scores_for(rows_)):.3f}")

    arguments = TrainingArguments(
        output_dir=str(out_dir / "trainer"),
        num_train_epochs=epochs,
        max_steps=max_steps,
        # fp32 at 3072 tokens: 8 is an OOM on a 15 GiB T4 the moment the longest rows land together.
        per_device_train_batch_size=4,
        per_device_eval_batch_size=8,
        gradient_accumulation_steps=4,
        # fp32 activations over 22 layers do not fit otherwise; checkpointing trades a little speed
        # for the run existing at all, which is the correct trade on a free T4.
        gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
        learning_rate=2e-5,
        # transformers 5 dropped `warmup_ratio`; a constant is clearer than a fraction at this size
        # and survives the smoke run (`max_steps=20` would round 6% of it down to one step).
        warmup_steps=40,
        lr_scheduler_type="cosine",
        eval_strategy="steps",  # transformers < 4.46 spells it evaluation_strategy
        eval_steps=every,
        save_strategy="steps",
        save_steps=every,
        save_total_limit=3,
        load_best_model_at_end=True,
        metric_for_best_model="auc",
        greater_is_better=True,
        logging_steps=20,
        report_to=[],
        fp16=precision == "fp16",
        bf16=precision == "bf16",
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
    report = {k: v for k, v in test_metrics.items()}
    (out_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    # The tab is not storage either: a judge that only exists in a browser dies with it.
    if len(sys.argv) > 7 and sys.argv[7]:
        from huggingface_hub import HfApi

        api = HfApi()
        api.create_repo(sys.argv[7], exist_ok=True)
        api.upload_folder(
            folder_path=str(best),
            repo_id=sys.argv[7],
            commit_message=f"sufficiency judge, test auc {report.get('test_auc', 0):.3f}",
        )
        api.upload_file(
            path_or_fileobj=str(out_dir / "report.json"),
            path_in_repo="report.json",
            repo_id=sys.argv[7],
            commit_message="report",
        )
        print("pushed", sys.argv[7])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
