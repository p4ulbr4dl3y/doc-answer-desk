"""Walking skeleton: a corpus file -> ingest -> question -> answer with a citation.

Runs through the real CLI entry point with reference plugins from `ocrrag_core.testing`,
so it needs no model, no database and no network. A real PDF stays an integration-level
scenario: parsing one requires an OCR engine, which this fast gate deliberately avoids.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ocrrag_cli import main
from ocrrag_core import Registry
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)

SPEC = """
version: "2"
corpus: e2e
corpus_version: v1
options:
  chunk: {min_tokens: 1}
stages:
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""

CORPUS_SPEC = """
version: "2"
corpus: e2e
corpus_version: v1
options:
  chunk: {min_tokens: 1}
stages:
  - {port: connector, plugin: fake}
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""


def _registry(docs: dict[str, bytes] | None = None) -> Registry:
    registry = Registry()
    if docs is not None:
        registry.register_instance("connector", FakeConnector(docs))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    return registry


@pytest.mark.e2e
def test_file_to_answer_with_citation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    corpus = tmp_path / "act.txt"
    corpus.write_text(
        "Акт приёма-передачи подписан директором Ивановым.\f"
        "Оплата по договору произведена в полном объёме.",
        encoding="utf-8",
    )
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    registry = _registry()

    assert main(["index", str(corpus), "--spec", str(spec), "--json"], registry=registry) == 0
    indexed = json.loads(capsys.readouterr().out)
    document = indexed["documents"][0]
    assert document["pages"] == 2
    assert document["chunks"] >= 2

    assert main(["ask", "кто подписал акт", "--spec", str(spec), "--json"], registry=registry) == 0
    answer = json.loads(capsys.readouterr().out)["answer"]

    assert answer["citations"], "the answer must be grounded in the ingested document"
    citation = answer["citations"][0]
    assert citation["document_id"] == document["document_id"]
    assert 0 <= citation["page_from"] <= citation["page_to"] <= 1


@pytest.mark.e2e
def test_session_survives_separate_cli_invocations(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    corpus = tmp_path / "act.txt"
    corpus.write_text("Акт подписан директором.\fОплата произведена.", encoding="utf-8")
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    sessions = tmp_path / "sessions"
    registry = _registry()

    assert main(["index", str(corpus), "--spec", str(spec)], registry=registry) == 0
    capsys.readouterr()

    for question in ("кто подписал", "а оплата?"):
        code = main(
            [
                "ask",
                question,
                "--spec",
                str(spec),
                "--session",
                "s1",
                "--sessions",
                str(sessions),
                "--json",
            ],
            registry=registry,
        )
        assert code == 0
        assert json.loads(capsys.readouterr().out)["answer"]["citations"]

    assert main(["sessions", "--sessions", str(sessions), "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)["sessions"]
    assert [item["session_id"] for item in listed] == ["s1"]
    assert listed[0]["title"] == "кто подписал"


@pytest.mark.e2e
def test_connector_corpus_to_answer_with_citation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No paths on the command line: the connector's own discovery drives the ingest."""
    docs = {
        "act.txt": "Акт подписан директором Ивановым.\nОплата произведена.".encode(),
        "policy.txt": "Инструкция по охране труда.".encode(),
    }
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(CORPUS_SPEC, encoding="utf-8")
    registry = _registry(docs)

    assert main(["index", "--spec", str(spec), "--json"], registry=registry) == 0
    indexed = json.loads(capsys.readouterr().out)
    assert [document["source"] for document in indexed["documents"]] == ["act.txt", "policy.txt"]

    assert main(["ask", "кто подписал акт", "--spec", str(spec), "--json"], registry=registry) == 0
    answer = json.loads(capsys.readouterr().out)["answer"]
    assert answer["citations"], "the answer must be grounded in the discovered corpus"
    assert answer["citations"][0]["document_id"] == indexed["documents"][0]["document_id"]


@pytest.mark.e2e
def test_reindexing_the_same_file_is_idempotent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    corpus = tmp_path / "act.txt"
    corpus.write_text("Один документ.", encoding="utf-8")
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    registry = _registry()

    assert main(["index", str(corpus), "--spec", str(spec), "--json"], registry=registry) == 0
    first = json.loads(capsys.readouterr().out)
    assert main(["index", str(corpus), "--spec", str(spec), "--json"], registry=registry) == 0
    second = json.loads(capsys.readouterr().out)

    assert first["namespace"] == second["namespace"]
    assert first["documents"][0]["document_id"] == second["documents"][0]["document_id"]
