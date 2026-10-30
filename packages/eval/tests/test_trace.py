"""Trace plumbing: the eval points the answerer at a file without moving the namespace."""

from __future__ import annotations

from pathlib import Path

import pytest
from ocrrag_core import ConfigError, PipelineSpec, StageRef, hash_spec
from ocrrag_eval import run_eval
from ocrrag_eval.runner import _with_answer_trace

ROOT = Path(__file__).parents[3]
SPEC = ROOT / "configs/experiments/smoke.yaml"
DATA = Path(__file__).parent / "data"


def _spec_with_answerer() -> PipelineSpec:
    return PipelineSpec(
        corpus="t",
        corpus_version="v1",
        stages=(
            StageRef(port="store", plugin="fake"),
            StageRef(port="answerer", plugin="fake", config={"base_url": "http://test"}),
        ),
    )


def test_trace_path_is_absolute_and_leaves_the_hash_alone() -> None:
    spec = _spec_with_answerer()
    traced = _with_answer_trace(spec, "docs/trace.jsonl")

    stage = traced.stage("answerer")
    assert stage is not None
    assert stage.config == {
        "base_url": "http://test",
        "trace_path": str(Path("docs/trace.jsonl").resolve()),
    }
    assert hash_spec(spec) == hash_spec(traced), "tracing is diagnostics, not identity"


def test_trace_without_an_answerer_stage_is_a_config_error() -> None:
    spec = PipelineSpec(
        corpus="t", corpus_version="v1", stages=(StageRef(port="store", plugin="fake"),)
    )
    with pytest.raises(ConfigError, match="answerer"):
        _with_answer_trace(spec, "trace.jsonl")


async def test_trace_without_answers_is_a_config_error() -> None:
    with pytest.raises(ConfigError, match="answers"):
        await run_eval(
            spec_path=SPEC,
            corpus_path=DATA,
            smoke=True,
            spans_per_document=1,
            trace_out=DATA / "trace.jsonl",
        )
