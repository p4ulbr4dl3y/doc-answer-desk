"""Retrieval quality metrics. Pure functions, shared by every backend and model.

They are the only definition of "стало хуже": eval compares numbers produced here.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence


def recall_at_k(retrieved: Sequence[str], relevant: Iterable[str], k: int) -> float:
    relevant_set = set(relevant)
    if not relevant_set:
        return 0.0
    top = set(retrieved[:k])
    return len(top & relevant_set) / len(relevant_set)


def precision_at_k(retrieved: Sequence[str], relevant: Iterable[str], k: int) -> float:
    if k <= 0:
        return 0.0
    relevant_set = set(relevant)
    top = retrieved[:k]
    if not top:
        return 0.0
    return len(set(top) & relevant_set) / len(top)


def reciprocal_rank(retrieved: Sequence[str], relevant: Iterable[str]) -> float:
    relevant_set = set(relevant)
    for rank, chunk_id in enumerate(retrieved, start=1):
        if chunk_id in relevant_set:
            return 1.0 / rank
    return 0.0


def mean_reciprocal_rank(
    retrieved_lists: Sequence[Sequence[str]], relevant: Sequence[Iterable[str]]
) -> float:
    if len(retrieved_lists) != len(relevant):
        raise ValueError("one relevance list per query required")
    if not retrieved_lists:
        return 0.0
    total = sum(
        reciprocal_rank(retrieved, rel)
        for retrieved, rel in zip(retrieved_lists, relevant, strict=True)
    )
    return total / len(retrieved_lists)


def ndcg_at_k(grades: Mapping[str, float], retrieved: Sequence[str], k: int) -> float:
    """Grades: chunk_id -> relevance (0 = irrelevant). Gain 2^rel - 1, log2 discount."""
    if k <= 0:
        return 0.0
    dcg = 0.0
    for rank, chunk_id in enumerate(retrieved[:k], start=1):
        gain = 2 ** grades.get(chunk_id, 0.0) - 1
        dcg += gain / math.log2(rank + 1)
    ideal = sorted(grades.values(), reverse=True)[:k]
    idcg = sum((2**rel - 1) / math.log2(rank + 1) for rank, rel in enumerate(ideal, start=1))
    return dcg / idcg if idcg else 0.0


def citation_precision(cited: Sequence[str], supported: Iterable[str]) -> float:
    """Share of citations that actually support the answer (judged by a human or judge model)."""
    if not cited:
        return 0.0
    return len(set(cited) & set(supported)) / len(set(cited))
