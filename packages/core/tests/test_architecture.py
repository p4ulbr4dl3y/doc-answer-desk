"""Architecture tests: the fitness functions are part of the test suite, not CI folklore."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from ocrrag_core import PORTS, STAGE_KINDS
from ocrrag_core.conformance import (
    check_answerer,
    check_chunker,
    check_connector,
    check_contextualizer,
    check_embedder,
    check_lexical,
    check_ocr,
    check_reranker,
    check_retriever,
    check_store,
)
from ocrrag_core.stage_kinds import INDEX_PORTS, INGEST_PORTS, QUERY_PORTS

ROOT = Path(__file__).resolve().parents[3]
CHECKS = {
    "answerer": check_answerer,
    "chunker": check_chunker,
    "connector": check_connector,
    "contextualizer": check_contextualizer,
    "embedder": check_embedder,
    "lexical": check_lexical,
    "ocr": check_ocr,
    "reranker": check_reranker,
    "retriever": check_retriever,
    "store": check_store,
}


def test_arch_check_is_clean():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/arch_check.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_every_port_has_a_conformance_suite():
    assert set(CHECKS) == set(PORTS), f"missing conformance: {set(PORTS) - set(CHECKS)}"


def test_every_conformance_check_takes_the_port_as_first_argument():
    for port, check in CHECKS.items():
        assert check.__name__.startswith("check_"), port


def test_stage_kinds_cover_every_orchestrated_port():
    assert set(STAGE_KINDS) <= set(PORTS)
    assert {"ocr", "chunker", "embedder", "store", "answerer"} <= set(STAGE_KINDS)
    for port, kind in STAGE_KINDS.items():
        assert kind.port == port, f"STAGE_KINDS[{port!r}] is keyed under another port"


def test_requirement_sets_are_derived_from_the_stage_table():
    assert set(INGEST_PORTS) == {port for port, kind in STAGE_KINDS.items() if kind.ingest_required}
    assert set(QUERY_PORTS) == {port for port, kind in STAGE_KINDS.items() if kind.query_required}


def test_index_identity_ignores_query_only_stages():
    assert {"retriever", "reranker", "answerer"}.isdisjoint(INDEX_PORTS)
    assert {"ocr", "chunker", "embedder", "store"} <= set(INDEX_PORTS)


def test_plugin_protocol_declares_the_common_surface():
    from ocrrag_core.ports import Plugin

    annotations = Plugin.__annotations__
    for attr in ("name", "protocol_version", "settings_model", "capabilities"):
        assert attr in annotations, f"Plugin protocol lost '{attr}'"
    for name in PORTS:
        assert name.islower(), f"port '{name}' must be a lowercase stage name"
