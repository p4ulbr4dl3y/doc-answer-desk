"""Test helpers: fake-only pipelines, no network, no docker."""

from __future__ import annotations

from typing import Any

from ocrrag_core import (
    ChunkOptions,
    PipelineSpec,
    Registry,
    RetrieveOptions,
    StageOptions,
    StageRef,
    registry_with,
)
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeContextualizer,
    FakeEmbedder,
    FakeOcr,
    FakeReranker,
    FakeRetriever,
    FakeStore,
)

DOC_TEXT = (
    "аренда помещения договор номер сорок два\n"
    "арендодатель и арендатор подписали акт\n"
    "\f"
    "оплата производится ежемесячно до пятого числа\n"
    "штраф за просрочку платежа"
)
DOC_URI = "doc-1"
OTHER_TEXT = "инструкция по охране труда и технике безопасности"

DEFAULT_STAGES: tuple[str, ...] = ("connector", "ocr", "chunker", "embedder", "store", "answerer")


def factories(**overrides: dict[str, Any]) -> dict[str, dict[str, Any]]:
    base: dict[str, dict[str, Any]] = {
        "connector": {"fake": lambda: FakeConnector({DOC_URI: DOC_TEXT.encode()})},
        "ocr": {"fake": FakeOcr},
        "chunker": {"fake": FakeChunker},
        "contextualizer": {"fake": FakeContextualizer},
        "embedder": {"fake": FakeEmbedder},
        "store": {"fake": FakeStore},
        "answerer": {"fake": FakeAnswerer},
        "retriever": {"fake": FakeRetriever},
        "reranker": {"fake": FakeReranker},
    }
    base.update(overrides)
    return base


def make_registry(**overrides: dict[str, Any]) -> Registry:
    return registry_with(factories(**overrides))


def default_options() -> StageOptions:
    return StageOptions(
        chunk=ChunkOptions(max_tokens=6, overlap=2, min_tokens=1),
        retrieve=RetrieveOptions(k=3),
    )


def make_spec(
    *,
    without: tuple[str, ...] = (),
    extra: tuple[str, ...] = (),
    with_contextualizer: bool = False,
    options: StageOptions | None = None,
    **spec_kwargs: Any,
) -> PipelineSpec:
    ports = [port for port in DEFAULT_STAGES if port not in without]
    if with_contextualizer:
        ports.insert(ports.index("chunker") + 1, "contextualizer")
    ports.extend(extra)
    stages = tuple(StageRef(port=port, plugin="fake") for port in ports)
    return PipelineSpec(
        corpus="test",
        corpus_version="v1",
        options=options or default_options(),
        stages=stages,
        **spec_kwargs,
    )


__all__ = [
    "DOC_TEXT",
    "DOC_URI",
    "OTHER_TEXT",
    "factories",
    "make_registry",
    "make_spec",
]
