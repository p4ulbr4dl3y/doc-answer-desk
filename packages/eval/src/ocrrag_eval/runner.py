"""Ingest a recorded corpus, score a dataset, build a snapshot.

The runner is shared by the CLI and the tests: `make eval` and the gate test must take the
same path, otherwise a green test proves nothing about the command that guards the branch.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ocrrag_core import (
    Chunk,
    ChunkOptions,
    ConfigError,
    Document,
    Pipeline,
    PipelineSpec,
    RawDoc,
    Registry,
    Spec,
    StageRef,
)
from ocrrag_core.spec import load_spec
from ocrrag_core.testing import FakeStore

from .corpus import CorpusDoc, load_corpus
from .dataset import Dataset, Prediction, build_span_dataset, load_dataset
from .metrics import evaluate
from .replay import REPLAY_MEDIA_TYPE, ReplayOcr
from .smoke import DIM, SmokeEmbedder
from .snapshot import Snapshot, make_snapshot


class EvalRun(Spec):
    """Everything one eval run produced, so callers print or assert without re-deriving."""

    documents: int
    pages: int
    skipped_pages: int
    chunks: int
    dataset: Dataset
    predictions: tuple[Prediction, ...]
    metrics: dict[str, float]
    snapshot: Snapshot


async def ingest_corpus(
    pipeline: Pipeline, corpus: Sequence[CorpusDoc]
) -> tuple[tuple[Document, ...], tuple[Chunk, ...]]:
    """One `ingest_document` per recorded document; chunks stay in pipeline order."""
    documents: list[Document] = []
    chunks: list[Chunk] = []
    for item in corpus:
        raw = RawDoc(uri=item.uri, data=item.data, media_type=REPLAY_MEDIA_TYPE)
        result = await pipeline.ingest_document(raw)
        documents.append(result.document)
        chunks.extend(result.chunks)
    return tuple(documents), tuple(chunks)


async def predict_retrieval(
    pipeline: Pipeline, dataset: Dataset, *, k: int
) -> tuple[Prediction, ...]:
    """Top-`k` chunk ids per question, in dataset order."""
    if k < 1:
        raise ConfigError(f"k must be >= 1, got {k}")
    predictions: list[Prediction] = []
    for question in dataset.questions:
        hits = await pipeline.retrieve(question.query, k=k)
        document_ids: list[str] = []
        for hit in hits:
            if hit.chunk.document_id not in document_ids:
                document_ids.append(hit.chunk.document_id)
        predictions.append(
            Prediction(
                id=question.id,
                chunk_ids=tuple(hit.chunk.id for hit in hits),
                document_ids=tuple(document_ids),
            )
        )
    return tuple(predictions)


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
    k: int = 0,
) -> EvalRun:
    """Build the pipeline from a spec, ingest the corpus, retrieve, score, snapshot."""
    corpus_dir = _as_path(corpus_path)
    registry = build_registry(smoke=smoke)
    spec = load_spec_with_overrides(
        spec_path, tokenizer=tokenizer, max_tokens=max_tokens, overlap=overlap
    )
    pipeline = await Pipeline.build(spec, registry)
    try:
        corpus = load_corpus(corpus_dir, limit=limit)
        documents, chunks = await ingest_corpus(pipeline, corpus)
        if dataset_path is not None:
            dataset = load_dataset(_as_path(dataset_path))
        else:
            dataset = build_span_dataset(
                corpus_dir.name, documents, chunks, per_document=spans_per_document
            )
        top_k = k or spec.options.retrieve.k
        predictions = await predict_retrieval(pipeline, dataset, k=top_k)
        metrics = evaluate(predictions, dataset.questions)
        snapshot = make_snapshot(
            dataset=dataset, namespace=pipeline.namespace, k=top_k, metrics=metrics
        )
    finally:
        await pipeline.aclose()
    return EvalRun(
        documents=len(documents),
        pages=sum(len(document.pages) for document in documents),
        skipped_pages=sum(int(document.attrs.get("skipped_pages", 0)) for document in documents),
        chunks=len(chunks),
        dataset=dataset,
        predictions=predictions,
        metrics=metrics,
        snapshot=snapshot,
    )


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
    return registry


def load_spec_with_overrides(
    path: str | Path, *, tokenizer: str = "", max_tokens: int = 0, overlap: int = -1
) -> PipelineSpec:
    """Apply CLI overrides to a spec: the tokenizer file and the chunk budget.

    `max_tokens` and `overlap` live in `options.chunk`, so the pipeline hash (and therefore
    the store namespace) changes with them: two overlap values never share a namespace.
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
    if not tokenizer:
        return spec
    stages: list[StageRef] = []
    overridden = False
    for stage in spec.stages:
        if stage.port == "chunker":
            config: dict[str, Any] = {**stage.config, "tokenizer_path": tokenizer}
            stage = stage.model_copy(update={"config": config})
            overridden = True
        stages.append(stage)
    if not overridden:
        raise ConfigError(f"{path}: --tokenizer given, but the spec has no chunker stage")
    return spec.model_copy(update={"stages": tuple(stages)})
