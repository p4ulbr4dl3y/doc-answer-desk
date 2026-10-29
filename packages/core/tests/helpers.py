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


def factories(**overrides: dict[str, Any]) -> dict[str, dict[str, Any]]:
    base: dict[str, dict[str, Any]] = {
        "connector": {"fake": lambda: FakeConnector({DOC_URI: DOC_TEXT.encode()})},
        "ocr": {"fake": FakeOcr},
        "chunker": {"fake": FakeChunker},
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


def make_spec(**overrides: Any) -> PipelineSpec:
    params: dict[str, Any] = {
        "namespace": "test",
        "options": StageOptions(
            chunk=ChunkOptions(max_tokens=6, overlap=2, min_tokens=1),
            retrieve=RetrieveOptions(k=3),
        ),
        "connector": StageRef(plugin="fake"),
        "ocr": StageRef(plugin="fake"),
        "chunker": StageRef(plugin="fake"),
        "embedder": StageRef(plugin="fake"),
        "store": StageRef(plugin="fake"),
        "answerer": StageRef(plugin="fake"),
    }
    params.update(overrides)
    return PipelineSpec(**params)
