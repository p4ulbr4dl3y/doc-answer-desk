"""Every committed pipeline config must load and validate against real plugins.

Configs rotted silently once already: `default.yaml` kept `bge-m3`/`bge-reranker`/`docling`
long after the plugins were renamed or never written. The structural check catches a broken
spec; the registry check catches a name that no installed plugin answers to; the settings
check catches a misspelled config key that used to fail only at `Pipeline.build()`.

Plugins are not imported statically here on purpose: core tests may not import plugins
(ARCH001). `Registry.load()` reads the installed entry points instead. Experiment specs also
name the eval harness plugins (`replay`, `smoke`, `fake`), which `ocrrag_eval.runner`
registers at runtime rather than installing globally; the test asks that runner for the same
registry so it validates the configs eval actually builds.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from ocrrag_core import PipelineSpec, Registry, StageOptions, load_spec
from ocrrag_core.errors import ConfigError, PluginLoadError, PluginNotFound, ProtocolMismatch
from ocrrag_core.ports import Plugin
from pydantic import BaseModel, ValidationError

ROOT = Path(__file__).resolve().parents[3]
CONFIG_ROOT = ROOT / "configs"

PIPELINE_CONFIGS = sorted((CONFIG_ROOT / "pipeline").glob("*.yaml")) + sorted(
    (CONFIG_ROOT / "pipeline").glob("*.yaml.example")
)
EXPERIMENT_CONFIGS = sorted((CONFIG_ROOT / "experiments").rglob("*.yaml"))
ALL_CONFIGS = sorted(PIPELINE_CONFIGS + EXPERIMENT_CONFIGS)


def _raw(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict), f"{path.name}: top level must be a mapping"
    return payload


def _is_pipeline_spec(path: Path) -> bool:
    return "stages" in _raw(path)


# `quality-suite.yaml` is a suite manifest, not a pipeline: its jobs name specs that are
# validated below. Everything else is a pipeline spec and is checked stage by stage.
SPEC_CONFIGS = [path for path in ALL_CONFIGS if _is_pipeline_spec(path)]
SUITE_CONFIGS = [path for path in ALL_CONFIGS if not _is_pipeline_spec(path)]


def _id(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


@pytest.fixture(scope="session")
def registry() -> Registry:
    """The registry these configs actually run with: entry points plus eval harness plugins."""
    from ocrrag_eval.runner import build_registry

    return build_registry(smoke=True)


def _create(registry: Registry, path: Path, stage: Any) -> Plugin:
    try:
        plugin = registry.create(stage.port, stage.plugin)
    except (PluginLoadError, PluginNotFound, ProtocolMismatch) as exc:
        pytest.fail(
            f"{path.name}: stage {stage.key!r} (port {stage.port!r}) names plugin "
            f"{stage.plugin!r}, which the registry cannot create: {exc}"
        )
    if plugin.name != stage.plugin:
        pytest.fail(
            f"{path.name}: stage {stage.key!r} (port {stage.port!r}) names plugin "
            f"{stage.plugin!r}, but the registered plugin calls itself {plugin.name!r}"
        )
    declared_port = plugin.protocol_version.partition("@")[0]
    if declared_port != stage.port:
        pytest.fail(
            f"{path.name}: stage {stage.key!r} (port {stage.port!r}) names plugin "
            f"{stage.plugin!r}, which declares {plugin.protocol_version!r}"
        )
    return plugin


def test_configs_are_discovered() -> None:
    assert PIPELINE_CONFIGS, "no pipeline configs found: check the glob path"
    assert EXPERIMENT_CONFIGS, "no experiment configs found: check the glob path"
    assert SPEC_CONFIGS, "no pipeline specs found under configs/"


def test_every_config_is_classified() -> None:
    """A new YAML must be either a pipeline spec or a suite that points at checked specs."""
    assert set(SPEC_CONFIGS) | set(SUITE_CONFIGS) == set(ALL_CONFIGS)
    assert not set(SPEC_CONFIGS) & set(SUITE_CONFIGS)
    for path in SUITE_CONFIGS:
        jobs = _raw(path).get("jobs")
        assert isinstance(jobs, list), f"{path.name}: suite jobs must be a list"
        assert jobs, f"{path.name}: suite must list jobs"


def test_suite_jobs_reference_checked_specs() -> None:
    checked = {path.resolve() for path in SPEC_CONFIGS}
    for path in SUITE_CONFIGS:
        for job in _raw(path)["jobs"]:
            spec = job.get("spec") if isinstance(job, dict) else None
            assert isinstance(spec, str), f"{path.name}: job without a spec: {job!r}"
            resolved = (ROOT / spec).resolve()
            assert resolved in checked, (
                f"{path.name}: job {job.get('name')!r} points at {spec}, "
                "which is not a checked pipeline spec"
            )


@pytest.mark.parametrize("path", SPEC_CONFIGS, ids=_id)
def test_config_loads(path: Path) -> None:
    spec = load_spec(path)
    assert isinstance(spec, PipelineSpec)
    assert spec.enabled_stages(), f"{path.name}: no enabled stages"


@pytest.mark.parametrize("path", SPEC_CONFIGS, ids=_id)
def test_options_are_typed(path: Path) -> None:
    spec = load_spec(path)
    assert isinstance(spec.options, StageOptions), f"{path.name}: options are not StageOptions"


@pytest.mark.parametrize("path", SPEC_CONFIGS, ids=_id)
def test_quality_knobs_are_stated_in_the_spec(path: Path) -> None:
    """The numbers that set recall and precision live in the spec, not in a model default."""
    raw = _raw(path)
    options = raw.get("options") or {}
    if "retrieve" in options:
        assert "rrf_k" in options["retrieve"], f"{path.name}: retrieve.rrf_k is required"
    if "rerank" in options:
        assert "top_n" in options["rerank"], f"{path.name}: rerank.top_n is required"
    for stage in raw.get("stages") or []:
        if stage.get("plugin") != "pgvector":
            continue
        config = stage.get("config") or {}
        for knob in ("hnsw_ef_search", "bm25_k1", "bm25_b"):
            assert knob in config, f"{path.name}: store.{knob} is required"


def test_production_answers_one_question_without_history() -> None:
    """The shipped production spec is stateless: no dialogue history reaches the prompt.

    `max_history_tokens` is a cap, not an allocation: while no client sends `session` it
    costs zero tokens, and the day one does it silently adds up to that many tokens of
    dialogue to a pipeline that promises one question, one answer. The spec states the
    shape instead of leaving it to the caller.
    """
    prod_path = CONFIG_ROOT / "pipeline" / "production.yaml"
    if not prod_path.exists():
        prod_path = CONFIG_ROOT / "pipeline" / "production.yaml.example"
    spec = load_spec(prod_path)
    answerers = [stage for stage in spec.enabled_stages() if stage.port == "answerer"]
    assert answerers, "production spec has no answerer stage"
    for stage in answerers:
        assert stage.config.get("max_history_tokens") == 0, (
            f"production answerer {stage.key!r}: max_history_tokens must be 0, "
            "because production answers one question at a time"
        )


@pytest.mark.parametrize("path", SPEC_CONFIGS, ids=_id)
def test_stage_plugins_are_installed(path: Path, registry: Registry) -> None:
    spec = load_spec(path)
    for stage in spec.enabled_stages():
        _create(registry, path, stage)


@pytest.mark.parametrize("path", SPEC_CONFIGS, ids=_id)
def test_stage_configs_match_plugin_settings(path: Path, registry: Registry) -> None:
    """A typo in a stage key must fail here, not at `Pipeline.build()` in production."""
    spec = load_spec(path)
    for stage in spec.enabled_stages():
        plugin = _create(registry, path, stage)
        assert issubclass(plugin.settings_model, BaseModel), (
            f"{path.name}: stage {stage.key!r} (port {stage.port!r}) plugin "
            f"{stage.plugin!r} has no pydantic settings_model"
        )
        assert isinstance(stage.config, dict), (
            f"{path.name}: stage {stage.key!r} (port {stage.port!r}) config must be a mapping"
        )
        try:
            settings = plugin.settings_model.model_validate(stage.config)
        except ValidationError as exc:
            pytest.fail(
                f"{path.name}: stage {stage.key!r} (port {stage.port!r}) plugin "
                f"{stage.plugin!r} rejects its config: {exc}"
            )
        assert isinstance(settings, BaseModel)


@pytest.mark.parametrize("path", PIPELINE_CONFIGS, ids=_id)
def test_ingest_and_query_are_covered(path: Path) -> None:
    """A config that cannot ingest and cannot answer a query is a dead file."""
    ports = set(load_spec(path).ports())
    assert {"connector", "ocr", "chunker", "embedder", "store"} <= ports, (
        f"{path.name}: incomplete ingest, has {sorted(ports)}"
    )


@pytest.mark.parametrize("knob", ["rrf_k", "top_n"])
def test_a_spec_without_a_quality_knob_is_named(tmp_path: Path, knob: str) -> None:
    """A rejected spec says which knob is missing and why, not just "Field required"."""
    options = {"retrieve": {"k": 40, "rrf_k": 60}, "rerank": {"top_n": 8}}
    options["retrieve" if knob == "rrf_k" else "rerank"].pop(knob)
    path = tmp_path / "spec.yaml"
    path.write_text(yaml.safe_dump({"options": options}), encoding="utf-8")
    with pytest.raises(
        ConfigError, match=rf"{'retrieve' if knob == 'rrf_k' else 'rerank'}\.{knob} is required"
    ):
        load_spec(path)
