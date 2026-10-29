"""Every committed pipeline config must load and name plugins that actually exist.

Configs rotted silently once already: `default.yaml` kept `bge-m3`/`bge-reranker`/`docling`
long after the plugins were renamed or never written. The structural check catches a broken
spec; the entry-point check catches a name that no installed plugin answers to.

Plugins are not imported here on purpose: core tests may not import plugins (ARCH001).
`importlib.metadata` reads the installed entry points without executing the modules.
"""

from __future__ import annotations

from importlib.metadata import entry_points
from pathlib import Path

import pytest
from ocrrag_core import PipelineSpec, load_spec

CONFIGS = sorted((Path(__file__).resolve().parents[3] / "configs" / "pipeline").glob("*.yaml"))


def test_configs_are_discovered() -> None:
    assert CONFIGS, "no pipeline configs found: check the glob path"


@pytest.mark.parametrize("path", CONFIGS, ids=lambda path: path.name)
def test_config_loads(path: Path) -> None:
    spec = load_spec(path)
    assert isinstance(spec, PipelineSpec)
    assert spec.enabled_stages(), f"{path.name}: no enabled stages"


@pytest.mark.parametrize("path", CONFIGS, ids=lambda path: path.name)
def test_stage_plugins_are_installed(path: Path) -> None:
    spec = load_spec(path)
    for stage in spec.enabled_stages():
        group = f"ocrrag.{stage.port}"
        available = {entry.name for entry in entry_points(group=group)}
        assert stage.plugin in available, (
            f"{path.name}: stage {stage.port!r} names plugin {stage.plugin!r}, "
            f"installed in {group}: {sorted(available)}"
        )


@pytest.mark.parametrize("path", CONFIGS, ids=lambda path: path.name)
def test_ingest_and_query_are_covered(path: Path) -> None:
    """A config that cannot ingest and cannot answer a query is a dead file."""
    ports = set(load_spec(path).ports())
    assert {"connector", "ocr", "chunker", "embedder", "store"} <= ports, (
        f"{path.name}: incomplete ingest, has {sorted(ports)}"
    )
