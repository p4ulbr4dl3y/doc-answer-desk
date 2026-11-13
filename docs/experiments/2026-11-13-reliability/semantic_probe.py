"""Offline probe: can a cross-encoder separate supported answers from OOD answers?

Research only. Reads cached predictions and chunk text, calls the reranker through the
Colab gateway, and writes AUC/threshold results. No production code imports this module.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import psycopg

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / "runs"
DSN = "postgresql://yegor@127.0.0.1:5432/ocrrag"
NS = "ocrrag-plain-corpus-v2_uocr2-q4km-ru-v2-20261106_giga_1024_2b02488c"
RERANK_URL = "http://127.0.0.1:8085/v1/rerank"
CACHE = Path("/Users/yegor/ocrrag-row/data/cache/retrieval-v2/semantic.sqlite")
MARKER = re.compile(r"\[[^\[\]\s]+\]")
MAX_FALSE_REFUSAL = 0.05

PREDICTIONS = {
    "dev": RUNS / "dev-gate.predictions.jsonl",
    "ood": RUNS / "ood.gate2.predictions.jsonl",
    "clean": RUNS / "clean.qwen.predictions.jsonl",
}
DATASETS = {
    "dev": ROOT / "sets/dev-table-refusal.jsonl",
    "ood": ROOT / "sets/ood.jsonl",
    "clean": ROOT / "sets/clean.audited.jsonl",
}


@dataclass(frozen=True)
class Item:
    group: str
    id: str
    query: str
    must_refuse: bool
    refused: bool
    answer: str
    citations: tuple[str, ...]
    chunk_ids: tuple[str, ...]


def clean_text(text: str) -> str:
    return " ".join(MARKER.sub(" ", text).split())


def load_items() -> list[Item]:
    items: list[Item] = []
    for group, path in PREDICTIONS.items():
        labels = {
            str(row["id"]): row
            for row in map(json.loads, DATASETS[group].open(encoding="utf-8"))
        }
        for row in map(json.loads, path.open(encoding="utf-8")):
            label = labels.get(str(row["id"]))
            if label is None:
                continue
            answer = row.get("answer") or {}
            items.append(
                Item(
                    group=group,
                    id=str(row["id"]),
                    query=str(label["query"]),
                    must_refuse=bool(label.get("must_refuse")),
                    refused=answer.get("refused") is True,
                    answer=clean_text(str(answer.get("text") or "")),
                    citations=tuple(str(value) for value in answer.get("citations") or ()),
                    chunk_ids=tuple(str(value) for value in row.get("chunk_ids") or ()),
                )
            )
    return items


def fetch_texts(chunk_ids: set[str]) -> dict[str, str]:
    if not chunk_ids:
        return {}
    with psycopg.connect(DSN, autocommit=True) as connection:
        rows = connection.execute(
            "select chunk_id, text from rv2_chunks where ns = %s and chunk_id = any(%s)",
            (NS, sorted(chunk_ids)),
        ).fetchall()
    return {str(chunk_id): str(text) for chunk_id, text in rows}


def score_documents(
    query: str, documents: list[str], cache: sqlite3.Connection
) -> list[float | None]:
    keys = [
        hashlib.sha256((query + "\0" + document).encode()).hexdigest()
        for document in documents
    ]
    found = {
        key: score
        for key, score in cache.execute(
            f"select key, score from scores where key in ({','.join('?' * len(keys))})",
            keys,
        )
    }
    missing = [index for index, key in enumerate(keys) if key not in found]
    if missing:
        response = httpx.post(
            RERANK_URL,
            json={"query": query, "documents": [documents[index] for index in missing]},
            timeout=600,
        )
        response.raise_for_status()
        for item in response.json()["results"]:
            index = missing[int(item["index"])]
            raw = item.get("score", item.get("relevance_score"))
            if raw is None:
                raise RuntimeError(f"rerank result has no score: {item}")
            found[keys[index]] = float(raw)
        cache.executemany(
            "insert or replace into scores(key, score) values (?,?)",
            [(key, found[key]) for key in keys if key in found],
        )
        cache.commit()
    return [found.get(key) for key in keys]


def features(answer: float | None, cites: list[float]) -> dict[str, float | None]:
    cite_max = max(cites) if cites else None
    cite_min = min(cites) if cites else None
    cite_mean = sum(cites) / len(cites) if cites else None
    support = min(answer, cite_max) if answer is not None and cite_max is not None else answer
    return {
        "answer": answer,
        "cite_max": cite_max,
        "cite_min": cite_min,
        "cite_mean": cite_mean,
        "support": support,
        "answer_plus_cite": (
            answer + cite_max if answer is not None and cite_max is not None else answer
        ),
    }


def build_features() -> list[dict[str, Any]]:
    items = load_items()
    chunk_ids = {chunk_id for item in items for chunk_id in item.citations}
    texts = fetch_texts(chunk_ids)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    with sqlite3.connect(CACHE) as cache:
        cache.execute(
            "create table if not exists scores (key text primary key, score real not null)"
        )
        for index, item in enumerate(items, 1):
            if item.refused or not item.answer:
                continue
            cite_texts = [
                texts[chunk_id] for chunk_id in dict.fromkeys(item.citations) if chunk_id in texts
            ]
            scores = score_documents(item.query, [item.answer, *cite_texts], cache)
            answer_score = scores[0]
            cite_scores = [score for score in scores[1:] if score is not None]
            row = {
                "group": item.group,
                "id": item.id,
                "must_refuse": item.must_refuse,
                "answer": item.answer,
                "citations": len(cite_texts),
                "values": features(answer_score, cite_scores),
            }
            rows.append(row)
            print(
                f"{index}/{len(items)} {item.group} {item.id}"
                f" refuse={item.must_refuse} support={row['values']['support']}",
                flush=True,
            )
    return rows


def auc_lower_is_positive(positives: list[float], negatives: list[float]) -> float:
    """P(score of a false answer < score of a supported answer)."""
    if not positives or not negatives:
        return float("nan")
    wins = 0.0
    for positive in positives:
        for negative in negatives:
            if positive < negative:
                wins += 1
            elif positive == negative:
                wins += 0.5
    return wins / (len(positives) * len(negatives))


def threshold_for(
    positives: list[float], negatives: list[float], max_false_refusal: float
) -> dict[str, float | int]:
    limit = int(max_false_refusal * len(negatives))
    candidates = sorted(set(positives + negatives))
    best = {"threshold": float("-inf"), "caught": 0, "false_refusal": 0}
    for threshold in candidates:
        caught = sum(score <= threshold for score in positives)
        false_refusal = sum(score <= threshold for score in negatives)
        if false_refusal <= limit and caught > int(best["caught"]):
            best = {
                "threshold": threshold,
                "caught": caught,
                "false_refusal": false_refusal,
            }
    return best


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def pick(group: str, predicate: Any, feature: str) -> list[float]:
        return [
            float(row["values"][feature])
            for row in rows
            if row["group"] == group
            and predicate(row)
            and row["values"][feature] is not None
        ]

    dev_positive = pick("dev", lambda row: row["must_refuse"], "support")
    dev_negative = pick("dev", lambda row: not row["must_refuse"], "support")
    ood_positive = pick("ood", lambda row: row["must_refuse"], "support")
    clean_negative = pick("clean", lambda row: not row["must_refuse"], "support")
    result: dict[str, Any] = {
        "counts": {
            "dev_false_answers": len(dev_positive),
            "dev_answerable": len(dev_negative),
            "ood_false_answers": len(ood_positive),
            "clean_answerable": len(clean_negative),
        },
        "auc": {},
        "threshold": None,
        "ood_at_dev_threshold": None,
    }
    for feature in ("answer", "cite_max", "cite_min", "cite_mean", "support", "answer_plus_cite"):
        result["auc"][feature] = {
            "dev": auc_lower_is_positive(
                pick("dev", lambda row: row["must_refuse"], feature),
                pick("dev", lambda row: not row["must_refuse"], feature),
            ),
            "ood_vs_clean": auc_lower_is_positive(
                pick("ood", lambda row: row["must_refuse"], feature),
                pick("clean", lambda row: not row["must_refuse"], feature),
            ),
        }
    chosen = threshold_for(dev_positive, dev_negative, MAX_FALSE_REFUSAL)
    threshold = float(chosen["threshold"])
    result["threshold"] = {
        **chosen,
        "max_false_refusal": MAX_FALSE_REFUSAL,
        "ood_caught": sum(score <= threshold for score in ood_positive),
        "ood_total": len(ood_positive),
        "clean_false_refusal": sum(score <= threshold for score in clean_negative),
        "clean_total": len(clean_negative),
    }
    result["ood_at_dev_threshold"] = {
        "caught": sum(
            score <= threshold
            for score in pick("ood", lambda row: row["must_refuse"], "support")
        ),
        "total": len(ood_positive),
    }
    result["alternatives"] = {}
    for feature in ("answer", "cite_max", "cite_min", "cite_mean", "support", "answer_plus_cite"):
        positive = pick("dev", lambda row: row["must_refuse"], feature)
        negative = pick("dev", lambda row: not row["must_refuse"], feature)
        alternative = threshold_for(positive, negative, MAX_FALSE_REFUSAL)
        cut = float(alternative["threshold"])
        result["alternatives"][feature] = {
            **alternative,
            "ood_caught": sum(
                score <= cut
                for score in pick("ood", lambda row: row["must_refuse"], feature)
            ),
            "ood_total": len(ood_positive),
            "clean_false_refusal": sum(
                score <= cut
                for score in pick("clean", lambda row: not row["must_refuse"], feature)
            ),
            "clean_total": len(clean_negative),
        }
    return result


def main() -> None:
    rows = build_features()
    result = summarize(rows)
    (RUNS / "semantic-probe.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    with (RUNS / "semantic-probe.rows.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
