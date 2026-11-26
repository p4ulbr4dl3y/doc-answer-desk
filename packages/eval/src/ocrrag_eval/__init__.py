"""Eval and replay infrastructure.

`replay` turns recorded OCR output back into typed documents, so a pipeline can be
exercised end to end without a model, a GPU or a PDF. `dataset` owns golden and span
questions, `metrics` the versioned definitions of "worse", `snapshot` the gate.
"""

from __future__ import annotations

from .caching import CachingRegistry
from .chat_cache import (
    ChatCacheStats,
    ChatCacheStore,
    ChatCacheTransport,
    cache_metadata,
    chat_key,
)
from .corpus import CorpusDoc, load_corpus
from .dataset import (
    AnswerRecord,
    Dataset,
    Evidence,
    Prediction,
    Question,
    append_prediction,
    build_span_dataset,
    load_dataset,
    load_predictions,
    queries_fingerprint,
    resolve_evidence,
    select_split,
    write_dataset,
    write_predictions,
)
from .embed_cache import (
    EmbedCacheStats,
    EmbeddingCache,
    EmbeddingCacheStore,
    cache_scope,
    text_key,
)
from .metrics import (
    ANSWER_METRICS,
    METRICS,
    Metric,
    QuestionScore,
    applicable_answer_metrics,
    evaluate,
    evaluate_answers,
    per_answer_scores,
    per_question_scores,
    write_question_scores,
)
from .replay import REPLAY_MEDIA_TYPE, ReplayOcr, ReplaySettings
from .rerank_cache import RerankCache, RerankCacheStats, RerankCacheStore, pair_key
from .runner import (
    EvalRun,
    build_registry,
    ingest_corpus,
    load_spec_with_overrides,
    predict_answers,
    predict_retrieval,
    run_eval,
)
from .smoke import SmokeEmbedder, SmokeReranker, SmokeSettings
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
    "ANSWER_METRICS",
    "DROP_TOLERANCE",
    "METRICS",
    "REPLAY_MEDIA_TYPE",
    "AnswerRecord",
    "CachingRegistry",
    "ChatCacheStats",
    "ChatCacheStore",
    "ChatCacheTransport",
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
    "RerankCache",
    "RerankCacheStats",
    "RerankCacheStore",
    "SmokeEmbedder",
    "SmokeReranker",
    "SmokeSettings",
    "Snapshot",
    "append_prediction",
    "applicable_answer_metrics",
    "build_registry",
    "build_span_dataset",
    "cache_metadata",
    "cache_scope",
    "chat_key",
    "compare",
    "evaluate",
    "evaluate_answers",
    "ingest_corpus",
    "load_corpus",
    "load_dataset",
    "load_predictions",
    "load_snapshot",
    "load_spec_with_overrides",
    "make_snapshot",
    "pair_key",
    "per_answer_scores",
    "per_question_scores",
    "predict_answers",
    "predict_retrieval",
    "queries_fingerprint",
    "resolve_evidence",
    "run_eval",
    "select_split",
    "text_key",
    "write_dataset",
    "write_predictions",
    "write_question_scores",
    "write_snapshot",
]
