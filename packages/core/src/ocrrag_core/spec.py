"""Pipeline is data: a list of stages plus options. No stage names in the core code."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import Field

from .stage_kinds import validate_structure
from .types import (
    AnswerOptions,
    ChunkOptions,
    EmbedOptions,
    OcrOptions,
    RerankOptions,
    RetrieveOptions,
    Spec,
    StageOptions,
)


class StageRef(Spec):
    port: str
    plugin: str
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class PipelineSpec(Spec):
    version: str = "2"
    corpus: str = "docs"
    corpus_version: str = "v1"
    options: StageOptions = StageOptions()
    stages: tuple[StageRef, ...] = ()

    def enabled_stages(self) -> tuple[StageRef, ...]:
        return tuple(stage for stage in self.stages if stage.enabled)

    def stage(self, port: str) -> StageRef | None:
        for stage in self.enabled_stages():
            if stage.port == port:
                return stage
        return None

    def ports(self) -> tuple[str, ...]:
        return tuple(stage.port for stage in self.enabled_stages())


def load_spec(path: str | Path) -> PipelineSpec:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    spec = PipelineSpec.model_validate(raw)
    validate_structure(spec)
    return spec


__all__ = [
    "AnswerOptions",
    "ChunkOptions",
    "EmbedOptions",
    "OcrOptions",
    "PipelineSpec",
    "RerankOptions",
    "RetrieveOptions",
    "StageOptions",
    "StageRef",
    "load_spec",
]
