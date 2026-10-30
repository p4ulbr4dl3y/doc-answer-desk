"""CLI adapter: rendering, exit codes and the shared registry seam."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ocrrag_cli import main
from ocrrag_core import Registry
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)

SPEC = """
version: "2"
corpus: test
corpus_version: v1
stages:
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""


def _spec(tmp_path: Path) -> Path:
    path = tmp_path / "pipeline.yaml"
    path.write_text(SPEC, encoding="utf-8")
    return path


def _registry() -> Registry:
    registry = Registry()
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    return registry


def test_index_and_ask_share_one_namespace(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором.", encoding="utf-8")
    spec = _spec(tmp_path)
    registry = _registry()

    assert main(["index", str(document), "--spec", str(spec), "--json"], registry=registry) == 0
    indexed = json.loads(capsys.readouterr().out)
    assert indexed["command"] == "index"
    assert len(indexed["documents"]) == 1

    assert main(["ask", "кто подписал", "--spec", str(spec), "--json"], registry=registry) == 0
    answered = json.loads(capsys.readouterr().out)
    assert answered["command"] == "ask"
    assert answered["namespace"] == indexed["namespace"]
    assert answered["answer"]["citations"]


def test_human_output_names_the_document(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    document = tmp_path / "act.txt"
    document.write_text("Текст.", encoding="utf-8")

    code = main(["index", str(document), "--spec", str(_spec(tmp_path))], registry=_registry())

    assert code == 0
    out = capsys.readouterr().out
    assert "indexed" in out
    assert "namespace:" in out


def test_doctor_prints_the_stage_map(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["doctor", "--spec", str(_spec(tmp_path)), "--json"], registry=_registry()) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["command"] == "doctor"
    assert [stage["port"] for stage in payload["stages"]] == [
        "ocr",
        "chunker",
        "embedder",
        "store",
        "answerer",
    ]


def test_bad_spec_is_a_usage_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        ["doctor", "--spec", str(tmp_path / "missing.yaml")],
        registry=_registry(),
    )

    assert code == 2
    assert "cannot load pipeline spec" in capsys.readouterr().err


def test_runtime_error_is_exit_one(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        ["index", str(tmp_path / "missing.txt"), "--spec", str(_spec(tmp_path))],
        registry=_registry(),
    )

    assert code == 1
    assert "no such file" in capsys.readouterr().err


def test_empty_query_is_a_usage_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["ask", "   ", "--spec", str(_spec(tmp_path))], registry=_registry())

    assert code == 2
    assert "query is empty" in capsys.readouterr().err
