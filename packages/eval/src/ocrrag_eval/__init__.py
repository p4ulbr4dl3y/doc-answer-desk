"""Eval and replay infrastructure.

`replay` turns recorded OCR output back into typed documents, so a pipeline can be
exercised end to end without a model, a GPU or a PDF. `dataset` owns golden and span
questions, `metrics` the versioned definitions of "worse", `snapshot` the gate.
"""

from __future__ import annotations

from .corpus import CorpusDoc, load_corpus
from .dataset import (
    Dataset,
    Evidence,
    Prediction,
    Question,
    build_span_dataset,
    load_dataset,
    queries_fingerprint,
    resolve_evidence,
    select_split,
    write_dataset,
)
from .embed_cache import (
    CachingRegistry,
    EmbedCacheStats,
    EmbeddingCache,
    EmbeddingCacheStore,
    cache_scope,
    text_key,
)
from .metrics import (
    METRICS,
    Metric,
    QuestionScore,
    evaluate,
    per_question_scores,
    write_question_scores,
)
from .replay import REPLAY_MEDIA_TYPE, ReplayOcr, ReplaySettings
from .runner import (
    EvalRun,
    build_registry,
    ingest_corpus,
    load_spec_with_overrides,
    predict_retrieval,
    run_eval,
)
from .smoke import SmokeEmbedder, SmokeSettings
from .snapshot import (
    DROP_TOLERANCE,
    EvalRegression,
    MetricScore,
    Regression,
    Snapshot,
    compare,
    load_snapshot,
    make_snapshot,
    write_snapshot,
)

__all__ = [
    "DROP_TOLERANCE",
    "METRICS",
    "REPLAY_MEDIA_TYPE",
    "CachingRegistry",
    "CorpusDoc",
    "Dataset",
    "EmbedCacheStats",
    "EmbeddingCache",
    "EmbeddingCacheStore",
    "EvalRegression",
    "EvalRun",
    "Evidence",
    "Metric",
    "MetricScore",
    "Prediction",
    "Question",
    "QuestionScore",
    "Regression",
    "ReplayOcr",
    "ReplaySettings",
    "SmokeEmbedder",
    "SmokeSettings",
    "Snapshot",
    "build_registry",
    "build_span_dataset",
    "cache_scope",
    "compare",
    "evaluate",
    "ingest_corpus",
    "load_corpus",
    "load_dataset",
    "load_snapshot",
    "load_spec_with_overrides",
    "make_snapshot",
    "per_question_scores",
    "predict_retrieval",
    "queries_fingerprint",
    "resolve_evidence",
    "run_eval",
    "select_split",
    "text_key",
    "write_dataset",
    "write_question_scores",
    "write_snapshot",
]
