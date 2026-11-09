"""The shipped plain pipeline escalates to the rewrite answerer, and only there.

`plain.yaml` is the config a person runs, and the escalation chain is the one thing in it a
reader cannot check by eye: the second answerer only runs when the first names it, and a typo
in `id` is a pipeline that looks chained and never escalates. The spec validator checks the
shape at load time, so this test pins that the shipped file actually takes that shape - the
chain is a product decision, and a refactor that drops `escalate_to` should fail here instead
of quietly costing every refused question its second pass.

    uv run pytest tests/test_pipeline_plain_rewrite.py
"""

from __future__ import annotations

import pathlib

from ocrrag_core import load_spec

PLAIN = pathlib.Path(__file__).resolve().parent.parent / "configs/pipeline/plain.yaml"
EXPERIMENT = (
    pathlib.Path(__file__).resolve().parent.parent
    / "configs/experiments/replay-giga-plain-rewrite.yaml"
)


def test_shipped_plain_escalates_to_rewrite() -> None:
    spec = load_spec(PLAIN)
    primary = spec.primary_answerer()
    target = spec.escalation_target()

    assert primary is not None
    assert primary.plugin == "plain"
    assert target is not None
    assert target.plugin == "rewrite"
    assert target.id == primary.escalate_to


def test_the_deeper_stage_does_not_escalate_further() -> None:
    spec = load_spec(PLAIN)
    target = spec.escalation_target()
    assert target is not None
    assert target.escalate_to == ""


def test_the_answering_stage_keeps_its_own_window() -> None:
    """Two answerers, two windows: the second one narrows, it does not inherit."""
    spec = load_spec(PLAIN)
    primary = spec.primary_answerer()
    target = spec.escalation_target()
    assert primary is not None
    assert target is not None

    primary_hit_chars = int(primary.config["max_hit_chars"])
    target_hit_chars = int(target.config["max_hit_chars"])
    assert target_hit_chars <= primary_hit_chars


def test_the_experiment_spec_mirrors_the_shipped_chain() -> None:
    """The measured file and the shipped one must describe the same escalation."""
    for path in (PLAIN, EXPERIMENT):
        spec = load_spec(path)
        primary = spec.primary_answerer()
        target = spec.escalation_target()
        assert primary is not None
        assert target is not None
        assert primary.plugin == "plain"
        assert target.plugin == "rewrite"
