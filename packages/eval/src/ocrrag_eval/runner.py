"""Ingest a recorded corpus, score a dataset, build a snapshot.

The runner is shared by the CLI and the tests: `make eval` and the gate test must take the
same path, otherwise a green test proves nothing about the command that guards the branch.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ocrrag_core import (
    Answer,
    Chunk,
    ChunkOptions,
    ConfigError,
    Document,
    Hit,
    LlmFailed,
    Pipeline,
    PipelineSpec,
    RawDoc,
    Registry,
    Spec,
    StageRef,
)
from ocrrag_core.spec import load_spec
from ocrrag_core.testing import FakeStore

from .caching import CachingRegistry
from .corpus import RECORDING_PATTERN, CorpusDoc, load_corpus
from .dataset import (
    AnswerRecord,
    Dataset,
    Prediction,
    Question,
    append_prediction,
    build_span_dataset,
    load_dataset,
    load_predictions,
    resolve_evidence,
    select_split,
)
from .embed_cache import EmbedCacheStats, EmbeddingCache
from .metrics import (
    QuestionScore,
    applicable_answer_metrics,
    evaluate,
    evaluate_answers,
    per_answer_scores,
    per_question_scores,
)
from .replay import ReplayOcr
from .rerank_cache import RerankCache, RerankCacheStats
from .smoke import DIM, SmokeEmbedder, SmokeReranker
from .snapshot import Snapshot, make_snapshot

log = logging.getLogger(__name__)


class EvalRun(Spec):
    """Everything one eval run produced, so callers print or assert without re-deriving."""

    documents: int
    pages: int
    skipped_pages: int
    recovered_blocks: int
    dropped_blocks: int
    unknown_labels: int
    chunks: int
    dataset: Dataset
    predictions: tuple[Prediction, ...]
    metrics: dict[str, float]
    per_question: tuple[QuestionScore, ...]
    snapshot: Snapshot
    answer_metrics: dict[str, float] | None = None
    answer_per_question: tuple[QuestionScore, ...] = ()
    cache: EmbedCacheStats | None = None
    rerank_cache: RerankCacheStats | None = None


async def ingest_corpus(
    pipeline: Pipeline, corpus: Sequence[CorpusDoc]
) -> tuple[tuple[Document, ...], tuple[Chunk, ...]]:
    """One `ingest_document` per recorded document; chunks stay in pipeline order."""
    documents: list[Document] = []
    chunks: list[Chunk] = []
    for item in corpus:
        raw = RawDoc(uri=item.uri, data=item.data, media_type=item.media_type)
        result = await pipeline.ingest_document(raw)
        documents.append(result.document)
        chunks.extend(result.chunks)
    return tuple(documents), tuple(chunks)


def _prediction(question: Question, hits: Sequence[Hit]) -> Prediction:
    document_ids: list[str] = []
    for hit in hits:
        if hit.chunk.document_id not in document_ids:
            document_ids.append(hit.chunk.document_id)
    return Prediction(
        id=question.id,
        chunk_ids=tuple(hit.chunk.id for hit in hits),
        document_ids=tuple(document_ids),
    )


async def predict_retrieval(
    pipeline: Pipeline,
    dataset: Dataset,
    *,
    k: int,
    predictions_out: str | Path | None = None,
    resume: bool = False,
) -> tuple[Prediction, ...]:
    """Top-`k` chunk ids per question, in dataset order."""
    if k < 1:
        raise ConfigError(f"k must be >= 1, got {k}")
    sink = Path(predictions_out) if predictions_out else None
    seen: dict[str, Prediction] = {}
    if sink is not None:
        sink.parent.mkdir(parents=True, exist_ok=True)
        if resume and sink.exists():
            for pred in load_predictions(sink):
                seen[pred.id] = pred
            log.info("resumed %d predictions from %s", len(seen), sink)
        else:
            sink.unlink(missing_ok=True)

    predictions: list[Prediction] = []
    for question in dataset.questions:
        if question.id in seen:
            predictions.append(seen[question.id])
            continue
        hits = await pipeline.retrieve(question.query, k=k)
        pred = _prediction(question, hits)
        predictions.append(pred)
        if sink is not None:
            append_prediction(sink, pred)
    return tuple(predictions)


async def predict_answers(
    pipeline: Pipeline,
    dataset: Dataset,
    *,
    k: int,
    escalate: bool = False,
    predictions_out: str | Path | None = None,
    resume: bool = False,
) -> tuple[Prediction, ...]:
    """Retrieval ids plus the answerer's answer, so one run feeds both metric families.

    Retrieval is done separately from `ask` on purpose: `Prediction.chunk_ids` must describe
    the retrieval stage, not the chunks the model chose to cite, otherwise a citation change
    would silently look like a retrieval change. The hits are then handed back to `ask`, so
    the same search is not paid for twice.
    """
    if k < 1:
        raise ConfigError(f"k must be >= 1, got {k}")
    sink = Path(predictions_out) if predictions_out else None
    seen: dict[str, Prediction] = {}
    if sink is not None:
        sink.parent.mkdir(parents=True, exist_ok=True)
        if resume and sink.exists():
            for pred in load_predictions(sink):
                seen[pred.id] = pred
            log.info("resumed %d predictions from %s", len(seen), sink)
        else:
            sink.unlink(missing_ok=True)

    answered: list[Prediction] = []
    for question in dataset.questions:
        if question.id in seen:
            answered.append(seen[question.id])
            continue
        hits = await pipeline.retrieve(question.query, k=k)
        try:
            ask_kwargs: dict[str, Any] = {"hits": hits}
            if escalate:
                ask_kwargs["escalate"] = True
            answer = await pipeline.ask(question.query, **ask_kwargs)
        except LlmFailed as exc:
            # A slow or flaky provider must not throw away a run of hours: the question is
            # recorded with an empty answer, which the metrics count as a miss, and the
            # warning names it. Permanent errors still abort - those are plugin bugs.
            log.warning("answerer failed on %s: %s", question.id, exc)
            pred = _prediction(question, hits).model_copy(
                update={"answer": AnswerRecord(text="", citations=(), refused=None)}
            )
            answered.append(pred)
            if sink is not None:
                append_prediction(sink, pred)
            continue
        pred = _prediction(question, hits).model_copy(
            update={
                "answer": AnswerRecord(
                    text=answer.text,
                    citations=tuple(citation.chunk_id for citation in answer.citations),
                    refused=_refused(answer),
                    escalation=answer.escalation,
                )
            }
        )
        answered.append(pred)
        if sink is not None:
            append_prediction(sink, pred)
    return tuple(answered)


def _refused(answer: Answer) -> bool | None:
    """The typed flag only; the text is never interpreted.

    Refusal is a semantic claim about the corpus, so guessing it from wording would make the
    metric measure the guesser. An answerer that does not report one leaves the flag absent,
    and `refusal_correct` stays undefined by design.
    """
    return answer.refused


async def run_eval(
    *,
    spec_path: str | Path,
    corpus_path: str | Path,
    smoke: bool = False,
    dataset_path: str | Path | None = None,
    spans_per_document: int = 5,
    limit: int | None = None,
    tokenizer: str = "",
    max_tokens: int = 0,
    overlap: int = -1,
    strict_parse: bool = False,
    k: int = 0,
    embed_cache: str | Path | None = None,
    rerank_cache: str | Path | None = None,
    split: str = "",
    answers: bool = False,
    escalate: bool = False,
    predictions_out: str | Path | None = None,
    resume: bool = False,
    trace_out: str | Path | None = None,
    corpus_pattern: str = RECORDING_PATTERN,
) -> EvalRun:
    """Build the pipeline from a spec, ingest the corpus, retrieve, score, snapshot.

    `trace_out` turns on the answerer's turn log: one JSONL line per question, in dataset
    order. It is a diagnostic sink, not pipeline identity - `hash_spec` ignores it, so the
    traced run shares the namespace and the numbers of an untraced one.
    """
    corpus_dir = _as_path(corpus_path)
    registry: Registry = build_registry(smoke=smoke)
    caching: CachingRegistry | None = None
    if embed_cache is not None or rerank_cache is not None:
        caching = CachingRegistry(registry, embed_cache, rerank_cache)
        registry = caching
    spec = load_spec_with_overrides(
        spec_path,
        tokenizer=tokenizer,
        max_tokens=max_tokens,
        overlap=overlap,
        strict_parse=strict_parse,
    )
    if trace_out is not None:
        if not answers:
            raise ConfigError("trace_out needs answers=true: there is no answerer turn to trace")
        spec = _with_answer_trace(spec, _as_path(trace_out))
        # A trace is per run: leftovers from the previous run would merge two experiments.
        _as_path(trace_out).unlink(missing_ok=True)
    pipeline = await Pipeline.build(spec, registry)
    cache: EmbeddingCache | None = caching.cache if caching is not None else None
    rerank_cache_obj: RerankCache | None = caching.rerank_cache if caching is not None else None
    try:
        corpus = load_corpus(corpus_dir, limit=limit, pattern=corpus_pattern)
        documents, chunks = await ingest_corpus(pipeline, corpus)
        if dataset_path is not None:
            dataset = load_dataset(_as_path(dataset_path))
        else:
            dataset = build_span_dataset(
                corpus_dir.name, documents, chunks, per_document=spans_per_document
            )
        # Golden rows label quotes, not chunk ids: the ids come from this ingest, so a
        # different chunker reuses the same questions without re-annotation. The split is
        # applied before resolution, so a dev run depends only on dev rows.
        dataset = select_split(dataset, split)
        dataset = resolve_evidence(dataset, chunks, documents)
        top_k = k or spec.options.retrieve.k
        if answers:
            predictions = await predict_answers(
                pipeline,
                dataset,
                k=top_k,
                escalate=escalate,
                predictions_out=predictions_out,
                resume=resume,
            )
        else:
            predictions = await predict_retrieval(
                pipeline,
                dataset,
                k=top_k,
                predictions_out=predictions_out,
                resume=resume,
            )
        metrics = evaluate(predictions, dataset.questions)
        per_question = per_question_scores(predictions, dataset.questions)
        answer_metrics: dict[str, float] | None = None
        answer_rows: tuple[QuestionScore, ...] = ()
        if any(prediction.answer is not None for prediction in predictions):
            answer_names = applicable_answer_metrics(predictions, dataset.questions)
            answer_metrics = (
                evaluate_answers(predictions, dataset.questions, names=answer_names)
                if answer_names
                else None
            )
            answer_rows = per_answer_scores(predictions, dataset.questions, names=answer_names)
        snapshot = make_snapshot(
            dataset=dataset,
            namespace=pipeline.namespace,
            k=top_k,
            metrics=metrics,
            answer_metrics=answer_metrics,
        )
    finally:
        await pipeline.aclose()
    return EvalRun(
        documents=len(documents),
        pages=sum(len(document.pages) for document in documents),
        skipped_pages=_total(documents, "skipped_pages"),
        recovered_blocks=_total(documents, "recovered_blocks"),
        dropped_blocks=_total(documents, "dropped_blocks"),
        unknown_labels=_total(documents, "unknown_labels"),
        chunks=len(chunks),
        dataset=dataset,
        predictions=predictions,
        metrics=metrics,
        per_question=per_question,
        answer_metrics=answer_metrics,
        answer_per_question=answer_rows,
        snapshot=snapshot,
        cache=cache.stats if cache is not None else None,
        rerank_cache=rerank_cache_obj.stats if rerank_cache_obj is not None else None,
    )


def _total(documents: Sequence[Document], attr: str) -> int:
    """Parser loss counters live in `Document.attrs`: text, so they sum like integers."""
    return sum(int(document.attrs.get(attr, 0)) for document in documents)


def _as_path(value: str | Path) -> Path:
    """Resolve `~` once, at the edge: everything below works with plain `Path` objects."""
    return Path(value).expanduser()


def build_registry(*, smoke: bool) -> Registry:
    """Entry points, plus the replay engine, plus (in CI) deterministic stand-ins."""
    registry = Registry()
    registry.load()
    # The replay engine is part of the harness, not a shipped plugin: it only makes sense
    # next to a recorded corpus, so it is registered here and never discovered globally.
    registry.register("ocr", "replay", ReplayOcr)
    if smoke:
        registry.register("embedder", "smoke", SmokeEmbedder)
        registry.register("store", "fake", lambda: FakeStore(dim=DIM))
        registry.register("reranker", "smoke", SmokeReranker)
    return registry


def load_spec_with_overrides(
    path: str | Path,
    *,
    tokenizer: str = "",
    max_tokens: int = 0,
    overlap: int = -1,
    strict_parse: bool = False,
) -> PipelineSpec:
    """Apply CLI overrides to a spec: the tokenizer file, the chunk budget, parser mode.

    `max_tokens`, `overlap` and `strict_parse` are stage config, so the pipeline hash (and
    therefore the store namespace) changes with them: two parser modes never share a
    namespace, exactly like two overlap values.
    """
    spec = load_spec(_as_path(path))
    if max_tokens or overlap >= 0:
        chunk = spec.options.chunk
        updated = chunk.model_dump()
        if max_tokens:
            updated["max_tokens"] = max_tokens
        if overlap >= 0:
            updated["overlap"] = overlap
        spec = spec.model_copy(
            update={"options": spec.options.model_copy(update={"chunk": ChunkOptions(**updated)})}
        )
    if not tokenizer and not strict_parse:
        return spec
    stages: list[StageRef] = []
    tokenizer_done = strict_done = False
    for stage in spec.stages:
        config: dict[str, Any] = dict(stage.config)
        if tokenizer and stage.port == "chunker":
            config["tokenizer_path"] = tokenizer
            tokenizer_done = True
        # `strict_parse` belongs to the replay adapter, which is part of this package: the
        # flag exists to measure what parser tolerance bought on a recorded corpus.
        if strict_parse and stage.port == "ocr":
            if stage.plugin != "replay":
                raise ConfigError(
                    f"{path}: --strict-parse only applies to the replay engine, "
                    f"not {stage.plugin!r}"
                )
            config["strict_parse"] = True
            strict_done = True
        stages.append(stage.model_copy(update={"config": config}))
    if tokenizer and not tokenizer_done:
        raise ConfigError(f"{path}: --tokenizer given, but the spec has no chunker stage")
    if strict_parse and not strict_done:
        raise ConfigError(f"{path}: --strict-parse given, but the spec has no ocr stage")
    return spec.model_copy(update={"stages": tuple(stages)})


def _with_answer_trace(spec: PipelineSpec, path: str | Path) -> PipelineSpec:
    """Point the answerer at a trace file; absolute, so the plugin's cwd does not matter."""
    stages: list[StageRef] = []
    traced = False
    for stage in spec.stages:
        if stage.port == "answerer":
            config = {**stage.config, "trace_path": str(Path(path).resolve())}
            stage = stage.model_copy(update={"config": config})
            traced = True
        stages.append(stage)
    if not traced:
        raise ConfigError("trace_out needs an answerer stage in the spec")
    return spec.model_copy(update={"stages": tuple(stages)})
