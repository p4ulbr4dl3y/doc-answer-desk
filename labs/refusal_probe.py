"""Is "this answer refuses" separable from the answer text at all?

The generator is asked to do two jobs at once: write the answer and decide whether the fragments
contain one. Measured on LFM3 v3 over the 109-row test split it does the first well and the second
badly - 0 of 64 wrong refusals when data is present, but only 17 of 45 refusals when it is absent,
so 28 of 45 empty-data questions got an invented answer. Reordering the fields made it worse (8 of
14 against 10 of 14), and a grammar buys the shape, not the judgement.

This probe asks the question that decides whether a second, dedicated model is worth training: can a
linear model over the *answer text* tell a refusal from an answer? Nothing here is meant to ship -
a TF-IDF linear model is the floor, and a trained encoder has to beat it.

Two numbers matter, and they are not symmetric:

* `refusal recall` - of the questions whose gold is "no data", how many does the judge call a
  refusal. Every miss here is a confident invented answer.
* `over-decline` - of the questions that do have data, how many does the judge call a refusal.
  Every one of those is a lost answer.

Train on the teacher's prose targets, test on the model's own generations: the judge has to survive
that shift, because in production it will only ever see its own model.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from prompt_parts import answer_of, question_of


def served_prompt_text(prompt: list[dict[str, str]]) -> str:
    """The whole user turn: the question *and* the fragments it was asked against."""
    return "\n".join(m.get("content", "") for m in prompt if m.get("role") != "system")


def load_pairs(path: Path, parts: str) -> tuple[list[str], list[int]]:
    """`(text, label)` where label is 1 when the gold says the fragments hold no answer.

    `parts` decides what the judge is allowed to see, and the choice is the whole experiment:
    `answer` is what the model wrote (too late, the invention already happened), `question` is the
    question alone, `prompt` is the question plus the fragments - the only view in which "there is
    no answer here" is a fact about the world rather than about the model's prose.
    """
    texts, labels = [], []
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        question = question_of(row["prompt"])
        answer = answer_of(row.get("completion") or row.get("text") or "")
        served = "\n".join(m.get("content", "") for m in row["prompt"] if m.get("role") != "system")
        texts.append(
            {"answer": f"{question}\n{answer}", "question": question, "prompt": served}[parts]
        )
        labels.append(int(row["meta"]["variant"] == "refusal"))
    return texts, labels


def rows_for_probe(path: Path) -> tuple[list[str], list[int]]:
    """The same pairs out of an eval file: question + what the model actually answered."""
    texts, labels = [], []
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("gold_refused") in (None, ""):
            continue
        texts.append(f"{row['question']}\n{row.get('answer') or row.get('text') or ''}")
        labels.append(int(str(row["gold_refused"]).lower() == "true"))
    return texts, labels


def report(name: str, hits: list[int], labels: list[int], scores: list[float], auc: float) -> None:
    refusals = sum(labels)
    positives = len(labels) - refusals
    missed = sum(1 for hit, gold in zip(hits, labels, strict=True) if gold and not hit)
    over = sum(1 for hit, gold in zip(hits, labels, strict=True) if not gold and hit)
    mean_refusal = sum(s for s, g in zip(scores, labels, strict=True) if g) / max(refusals, 1)
    mean_answer = sum(s for s, g in zip(scores, labels, strict=True) if not g) / max(positives, 1)
    print(
        f"{name}: n={len(labels)} auc={auc:.3f} | refusal recall {refusals - missed}/{refusals} "
        f"| over-decline {over}/{positives} "
        f"| mean score: refusal {mean_refusal:.2f}, answer {mean_answer:.2f}"
    )


def main() -> int:
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.model_selection import StratifiedKFold, cross_val_predict
    from sklearn.pipeline import make_pipeline

    train_path = Path(sys.argv[1]).expanduser()
    eval_paths = [Path(p).expanduser() for p in sys.argv[2:]]
    texts, labels = load_pairs(train_path)
    print(f"teacher targets: {len(texts)} rows, {sum(labels)} refusals")

    def model() -> object:
        return make_pipeline(
            TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=2),
            LogisticRegression(max_iter=2000, class_weight="balanced", C=4.0),
        )

    fitted = model().fit(texts, labels)
    threshold = 0.5
    for path in eval_paths:
        probe_texts, probe_labels = rows_for_probe(path)
        scores = [float(p[1]) for p in fitted.predict_proba(probe_texts)]
        hits = [int(s >= threshold) for s in scores]
        report(
            f"{path.stem} (teacher-trained)",
            hits,
            probe_labels,
            scores,
            roc_auc_score(probe_labels, scores),
        )
        # Upper bound on this file alone: can the *model's own* refusals be told apart at all.
        folds = StratifiedKFold(n_splits=5, shuffle=True, random_state=0)
        inner = cross_val_predict(
            model(), probe_texts, probe_labels, cv=folds, method="predict_proba"
        )
        inner_scores = [float(p[1]) for p in inner]
        report(
            f"{path.stem} (5-fold, upper bound)",
            [int(s >= threshold) for s in inner_scores],
            probe_labels,
            inner_scores,
            roc_auc_score(probe_labels, inner_scores),
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
