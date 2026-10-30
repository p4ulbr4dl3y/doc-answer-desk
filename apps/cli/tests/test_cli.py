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
    FakeConnector,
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

CORPUS_SPEC = """
version: "2"
corpus: test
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


def _spec(tmp_path: Path, text: str = SPEC) -> Path:
    path = tmp_path / "pipeline.yaml"
    path.write_text(text, encoding="utf-8")
    return path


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


def test_index_without_paths_ingests_the_connector_corpus(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    docs = {"a.txt": "Первый документ.".encode(), "b.txt": "Второй документ.".encode()}

    code = main(
        ["index", "--spec", str(_spec(tmp_path, CORPUS_SPEC)), "--json"],
        registry=_registry(docs),
    )

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert [doc["source"] for doc in payload["documents"]] == ["a.txt", "b.txt"]


def test_index_on_an_empty_corpus_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(
        ["index", "--spec", str(_spec(tmp_path, CORPUS_SPEC))],
        registry=_registry({}),
    )

    assert code == 2
    assert "no sources" in capsys.readouterr().err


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


def test_session_ask_and_list(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором.", encoding="utf-8")
    spec = _spec(tmp_path)
    sessions = tmp_path / "sessions"
    registry = _registry()

    assert main(["index", str(document), "--spec", str(spec)], registry=registry) == 0
    capsys.readouterr()

    first = main(
        [
            "ask",
            "кто подписал",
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
    assert first == 0
    first_payload = json.loads(capsys.readouterr().out)
    assert first_payload["session"] == "s1"
    assert first_payload["answer"]["citations"]

    second = main(
        [
            "ask",
            "а когда?",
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
    assert second == 0
    assert json.loads(capsys.readouterr().out)["session"] == "s1"

    assert main(["sessions", "--sessions", str(sessions), "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)["sessions"]
    assert [item["session_id"] for item in listed] == ["s1"]
    assert listed[0]["title"] == "кто подписал"


def test_sessions_human_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    document = tmp_path / "act.txt"
    document.write_text("Текст.", encoding="utf-8")
    spec = _spec(tmp_path)
    sessions = tmp_path / "sessions"
    registry = _registry()
    assert main(["index", str(document), "--spec", str(spec)], registry=registry) == 0
    assert (
        main(
            ["ask", "вопрос", "--spec", str(spec), "--session", "s1", "--sessions", str(sessions)],
            registry=registry,
        )
        == 0
    )
    capsys.readouterr()

    assert main(["sessions", "--sessions", str(sessions)]) == 0
    out = capsys.readouterr().out
    assert "s1" in out
    assert "вопрос" in out


def test_sessions_on_an_empty_root(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["sessions", "--sessions", str(tmp_path / "missing")]) == 0
    assert "no sessions" in capsys.readouterr().out


def _indexed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> tuple[Path, Registry]:
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором.\nОплата произведена.", encoding="utf-8")
    spec = _spec(tmp_path)
    registry = _registry()
    assert main(["index", str(document), "--spec", str(spec)], registry=registry) == 0
    capsys.readouterr()
    return spec, registry


def test_search_returns_hits_without_an_answer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec, registry = _indexed(tmp_path, capsys)

    code = main(["search", "кто подписал", "--spec", str(spec), "--json"], registry=registry)

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["command"] == "search"
    assert payload["hits"]
    assert payload["hits"][0]["text"]
    assert payload["hits"][0]["score_kind"] == "cosine"
    assert "chunk" not in payload["hits"][0]


def test_search_human_output_names_pages_and_score(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec, registry = _indexed(tmp_path, capsys)

    code = main(["search", "оплата", "--spec", str(spec), "--limit", "1"], registry=registry)

    assert code == 0
    out = capsys.readouterr().out
    assert "[1] " in out
    assert "p.1" in out
    assert "score=" in out


def test_search_with_a_foreign_document_prints_no_hits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec, registry = _indexed(tmp_path, capsys)

    code = main(
        ["search", "акт", "--spec", str(spec), "--document", "nope"],
        registry=registry,
    )

    assert code == 0
    assert "no hits" in capsys.readouterr().out


def test_search_limit_is_bounded(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["search", "акт", "--spec", str(_spec(tmp_path)), "--limit", "0"])

    assert raised.value.code == 2


def test_search_accepts_the_short_k_alias(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec, registry = _indexed(tmp_path, capsys)

    assert main(["search", "акт", "--spec", str(spec), "-k", "1", "--json"], registry=registry) == 0
    assert len(json.loads(capsys.readouterr().out)["hits"]) == 1


def test_search_rejects_an_oversized_candidate_pool(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["search", "акт", "--spec", str(_spec(tmp_path)), "--candidates", "201"])

    assert raised.value.code == 2


def test_ask_limit_narrows_the_window(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    spec, registry = _indexed(tmp_path, capsys)

    code = main(
        ["ask", "кто подписал", "--spec", str(spec), "--limit", "1", "--json"], registry=registry
    )

    assert code == 0
    answer = json.loads(capsys.readouterr().out)["answer"]
    assert len(answer["citations"]) == 1, "the answerer must see the requested window"


def test_ask_accepts_the_short_k_alias(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    spec, registry = _indexed(tmp_path, capsys)

    assert main(["ask", "акт", "--spec", str(spec), "-k", "1", "--json"], registry=registry) == 0
    assert len(json.loads(capsys.readouterr().out)["answer"]["citations"]) == 1


def test_ask_limit_is_bounded(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["ask", "акт", "--spec", str(_spec(tmp_path)), "--limit", "0"])

    assert raised.value.code == 2


def test_an_oversized_session_query_does_not_start_a_journal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Validation runs before the journal: a rejected turn must leave no trace."""
    sessions = tmp_path / "sessions"

    code = main(
        [
            "ask",
            "x" * 2001,
            "--spec",
            str(_spec(tmp_path)),
            "--session",
            "s1",
            "--sessions",
            str(sessions),
        ],
        registry=_registry(),
    )

    assert code == 2
    assert "query is longer" in capsys.readouterr().err
    assert not (sessions / "s1.jsonl").exists()
