"""Pipeline is data: a list of stages plus options. No stage names in the core code."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final, Literal

import yaml
from pydantic import Field, ValidationError

from .errors import ConfigError
from .stage_kinds import STAGE_KINDS, validate_structure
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

QUALITY_KNOBS: Final = {("retrieve", "rrf_k"), ("rerank", "top_n")}


class StageRef(Spec):
    port: str
    plugin: str
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    # A pipeline has one stage per port except `answerer`: a second answerer is an
    # escalation target, and it exists only when a primary stage names it.
    id: str = ""
    # `escalate_to` names the id of another answerer stage in this spec. It is consulted
    # only when the caller asks for escalation and the primary answer refused: a second
    # trigger would be a new field and a new validation rule, not a string to branch on.
    escalate_to: str = ""

    @property
    def key(self) -> str:
        return f"{self.port}:{self.id}" if self.id else self.port


class PipelineSpec(Spec):
    version: Literal["2"] = "2"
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

    def answerer_stages(self) -> tuple[StageRef, ...]:
        return tuple(stage for stage in self.enabled_stages() if STAGE_KINDS[stage.port].chained)

    def primary_answerer(self) -> StageRef | None:
        """The answerer that runs first: the only one nothing escalates to."""
        stages = self.answerer_stages()
        if not stages:
            return None
        targets = {stage.escalate_to for stage in stages if stage.escalate_to}
        for stage in stages:
            if stage.id not in targets:
                return stage
        return stages[0]

    def escalation_target(self) -> StageRef | None:
        primary = self.primary_answerer()
        if primary is None or not primary.escalate_to:
            return None
        for stage in self.answerer_stages():
            if stage.id == primary.escalate_to:
                return stage
        return None

    def ports(self) -> tuple[str, ...]:
        return tuple(stage.port for stage in self.enabled_stages())


def _quality_knob_hint(exc: ValidationError) -> str:
    """Name the quality knob a spec forgot, instead of pydantic's bare "Field required".

    RRF damping and the rerank window have no default in the models on purpose: both move
    recall and precision, so the number belongs to the spec and its diff.
    """
    missing = [
        ".".join(str(part) for part in error["loc"][-2:])
        for error in exc.errors()
        if error["type"] == "missing" and tuple(error["loc"][-2:]) in QUALITY_KNOBS
    ]
    if not missing:
        return ""
    names = ", ".join(missing)
    return f"\n{names} is required: a quality parameter, state it in the spec"


def load_spec(path: str | Path) -> PipelineSpec:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    try:
        spec = PipelineSpec.model_validate(raw)
    except ValidationError as exc:
        hint = _quality_knob_hint(exc)
        if hint:
            raise ConfigError(f"{path}: {exc}{hint}") from exc
        raise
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
