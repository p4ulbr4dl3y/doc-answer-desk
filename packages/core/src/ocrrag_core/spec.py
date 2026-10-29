"""Pipeline is data, not inheritance: a yaml spec plus stage options."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import Field

from .types import (
    AnswerOptions,
    ChunkOptions,
    EmbedOptions,
    OcrOptions,
    RerankOptions,
    RetrieveOptions,
    Spec,
)


class StageRef(Spec):
    plugin: str
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class StageOptions(Spec):
    ocr: OcrOptions = OcrOptions()
    chunk: ChunkOptions = ChunkOptions()
    embed: EmbedOptions = EmbedOptions()
    retrieve: RetrieveOptions = RetrieveOptions()
    rerank: RerankOptions = RerankOptions()
    answer: AnswerOptions = AnswerOptions()


class PipelineSpec(Spec):
    version: str = "1"
    namespace: str = "default"
    options: StageOptions = StageOptions()

    connector: StageRef | None = None
    ocr: StageRef | None = None
    chunker: StageRef | None = None
    embedder: StageRef | None = None
    store: StageRef | None = None
    retriever: StageRef | None = None
    reranker: StageRef | None = None
    answerer: StageRef | None = None

    def stage(self, port: str) -> StageRef | None:
        ref = getattr(self, port)
        if ref is not None and not ref.enabled:
            return None
        return ref


def load_spec(path: str | Path) -> PipelineSpec:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return PipelineSpec.model_validate(raw)
