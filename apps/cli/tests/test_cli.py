"""The CLI contract: exit codes, the two streams, and the JSON envelope."""

from __future__ import annotations

from pathlib import Path

import pytest
from ocrrag_core import PermanentError
from ocrrag_services import PipelineService
from support import Harness, RefusingAnswerer


def test_index_and_ask_share_one_namespace(harness: Harness) -> None:
    document = harness.write("act.txt", "Акт подписан директором.")

    indexed = harness.run("index", str(document), "--json")
    answered = harness.run("ask", "кто подписал", "--json")

    assert indexed.code == 0
    assert answered.code == 0
    assert answered.body["namespace"] == indexed.body["namespace"]
    assert answered.body["answer"]["citations"]


def test_index_prints_the_summary_on_stdout_and_the_files_on_stderr(harness: Harness) -> None:
    """The law: stdout is the result, narration is stderr."""
    document = harness.write("act.txt", "Текст.")

    result = harness.run("index", str(document))

    assert result.code == 0
    assert "namespace:" in result.out
    assert "indexed 1 document" in result.out
    assert "act.txt" not in result.out
    assert "act.txt" in result.err


def test_index_reports_a_failed_file_and_still_finishes_the_batch(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = harness.write("good.txt", "Хороший документ.")
    bad = harness.write("bad.txt", "Документ, который сломает OCR.")
    original = PipelineService.ingest_file

    async def flaky(
        self: PipelineService,
        principal: object,
        path: Path,
        *,
        progress: object = None,
    ) -> object:
        if path.name == "bad.txt":
            raise PermanentError("the OCR engine exploded")
        return await original(self, principal, path, progress=progress)  # type: ignore[arg-type]

    monkeypatch.setattr(PipelineService, "ingest_file", flaky)

    result = harness.run("index", str(good), str(bad))

    assert result.code == 1, "a script must not read a partial batch as success"
    assert "bad.txt" in result.err
    assert "failed 1 document" in result.err
    assert "indexed 1 document" in result.out


def test_index_fail_fast_stops_before_the_next_file(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = harness.write("a.txt", "Первый.")
    second = harness.write("b.txt", "Второй.")
    original = PipelineService.ingest_file

    async def flaky(
        self: PipelineService,
        principal: object,
        path: Path,
        *,
        progress: object = None,
    ) -> object:
        if path.name == "a.txt":
            raise PermanentError("the OCR engine exploded")
        return await original(self, principal, path, progress=progress)  # type: ignore[arg-type]

    monkeypatch.setattr(PipelineService, "ingest_file", flaky)

    result = harness.run("index", str(first), str(second), "--fail-fast")

    assert result.code == 1
    assert "b.txt" not in result.err


def test_index_dry_run_touches_nothing(harness: Harness) -> None:
    document = harness.write("act.txt", "Текст.")

    result = harness.run("index", str(document), "--dry-run")
    listed = harness.run("documents", "list", "--json")

    assert result.code == 0
    assert str(document) in result.out
    assert listed.body["documents"] == []


def test_index_without_paths_ingests_the_connector_corpus(corpus_harness: Harness) -> None:
    result = corpus_harness.run("index", "--json")

    assert result.code == 0
    assert [document["source"] for document in result.body["documents"]] == ["act.txt", "b.txt"]


def test_index_on_an_empty_corpus_is_a_usage_error(harness: Harness) -> None:
    result = harness.run("index")

    assert result.code == 2
    assert "connector" in result.err, "the error names the port that is missing"


def test_paths_and_sources_are_mutually_exclusive(harness: Harness) -> None:
    document = harness.write("act.txt", "Текст.")

    result = harness.run("index", str(document), "--source", "a.txt")

    assert result.code == 2
    assert "not both" in result.err


def test_doctor_names_the_stages_and_the_resolved_paths(harness: Harness) -> None:
    result = harness.run("doctor")

    assert result.code == 0
    assert "stage ocr: fake" in result.out
    assert "spec:" in result.out
    assert "root sessions:" in result.out
    assert "modes: search, ask, index-paths" in result.out


def test_doctor_json_carries_the_identity_and_the_roots(harness: Harness) -> None:
    payload = harness.run("doctor", "--json").body

    assert payload["version"] == 1
    assert payload["command"] == "doctor"
    assert [stage["port"] for stage in payload["stages"]] == [
        "ocr",
        "chunker",
        "embedder",
        "store",
        "answerer",
    ]
    assert {root["name"] for root in payload["roots"]} == {"sessions", "uploads", "pages"}


def test_a_retrieval_only_pipeline_says_it_cannot_answer(retrieval_harness: Harness) -> None:
    doctor = retrieval_harness.run("doctor")
    asked = retrieval_harness.run("ask", "кто подписал")

    assert "modes: search, index-paths" in doctor.out
    assert "answerer" in asked.err, "a missing port is named, not guessed at"
    assert asked.code == 2


def test_bad_spec_is_a_usage_error(harness: Harness, tmp_path: Path) -> None:
    result = harness.run("doctor", "--spec", str(tmp_path / "missing.yaml"))

    assert result.code == 2
    assert "cannot load pipeline spec" in result.err


def test_runtime_error_is_exit_one(harness: Harness, tmp_path: Path) -> None:
    result = harness.run("index", str(tmp_path / "missing.txt"))

    assert result.code == 1
    assert "no such file" in result.err


def test_a_failure_never_writes_to_stdout(harness: Harness, tmp_path: Path) -> None:
    result = harness.run("doctor", "--spec", str(tmp_path / "missing.yaml"), "--json")

    assert result.out == ""
    assert '"kind": "config"' in result.err
    assert '"version": 1' in result.err


def test_empty_query_is_a_usage_error(harness: Harness) -> None:
    result = harness.run("ask", "   ")

    assert result.code == 2
    assert "query is empty" in result.err


def test_ask_prints_the_answer_then_its_citations(harness: Harness) -> None:
    harness.write("act.txt", "Акт подписан директором.")
    harness.run("index", str(harness.tmp / "act.txt"))

    result = harness.run("ask", "кто подписал")

    assert result.code == 0
    assert "Акт подписан директором." in result.out
    assert "citations:" in result.out
    assert "p.1" in result.out


def test_a_refusal_is_said_out_loud(harness: Harness) -> None:
    harness.write("act.txt", "Ничего про штраф.")
    harness.run("index", str(harness.tmp / "act.txt"))
    harness.answer_with(RefusingAnswerer())

    result = harness.run("ask", "а штраф?")

    assert "refused: the corpus holds no answer" in result.out


def test_search_returns_hits_without_an_answer(harness: Harness) -> None:
    harness.write("act.txt", "Акт подписан директором.\nОплата произведена.")
    harness.run("index", str(harness.tmp / "act.txt"))

    result = harness.run("search", "кто подписал", "--json")

    assert result.code == 0
    assert result.body["hits"]
    assert result.body["hits"][0]["snippet"], "the row quotes the window the server computed"
    assert result.body["hits"][0]["score_kind"] == "cosine"


def test_search_names_the_document_and_its_score(harness: Harness) -> None:
    harness.write("act.txt", "Акт подписан директором. Оплата произведена.")
    harness.run("index", str(harness.tmp / "act.txt"))

    result = harness.run("search", "оплата", "--limit", "1")

    assert result.code == 0
    assert "[1] " in result.out
    assert "p.1" in result.out
    assert "score=" in result.out


def test_search_with_a_foreign_document_prints_no_hits(harness: Harness) -> None:
    harness.write("act.txt", "Акт подписан директором.")
    harness.run("index", str(harness.tmp / "act.txt"))

    result = harness.run("search", "акт", "--document", "nope")

    assert result.code == 0
    assert "no hits" in result.out


def test_search_limit_is_bounded(harness: Harness) -> None:
    with pytest.raises(SystemExit) as raised:
        harness.run("search", "акт", "--limit", "0")

    assert raised.value.code == 2


def test_search_rejects_an_oversized_candidate_pool(harness: Harness) -> None:
    with pytest.raises(SystemExit) as raised:
        harness.run("search", "акт", "--candidates", "201")

    assert raised.value.code == 2


def test_a_bad_attribute_filter_is_a_usage_error(harness: Harness) -> None:
    result = harness.run("search", "акт", "--attr", "noequals")

    assert result.code == 2
    assert "key=value" in result.err


def test_session_ask_and_list(harness: Harness) -> None:
    harness.write("act.txt", "Акт подписан директором.")
    harness.run("index", str(harness.tmp / "act.txt"))

    first = harness.run(
        "ask", "кто подписал", "--session", "s1", "--sessions", str(harness.sessions), "--json"
    )
    second = harness.run(
        "ask", "а когда?", "--session", "s1", "--sessions", str(harness.sessions), "--json"
    )
    listed = harness.run("sessions", "--sessions", str(harness.sessions), "--json", with_spec=False)

    assert first.body["session"] == "s1"
    assert second.body["session"] == "s1"
    assert [item["session_id"] for item in listed.body["sessions"]] == ["s1"]
    assert listed.body["sessions"][0]["title"] == "кто подписал"


def test_sessions_human_output_names_the_dialogue(harness: Harness) -> None:
    harness.write("act.txt", "Текст.")
    harness.run("index", str(harness.tmp / "act.txt"))
    harness.run("ask", "вопрос", "--session", "s1", "--sessions", str(harness.sessions))

    result = harness.run("sessions", "--sessions", str(harness.sessions), with_spec=False)

    assert result.code == 0
    assert "s1" in result.out
    assert "вопрос" in result.out


def test_sessions_on_an_empty_root(harness: Harness, tmp_path: Path) -> None:
    result = harness.run("sessions", "--sessions", str(tmp_path / "missing"), with_spec=False)

    assert result.code == 0
    assert "no sessions" in result.out


def test_an_oversized_session_query_does_not_start_a_journal(harness: Harness) -> None:
    result = harness.run("ask", "x" * 2001, "--session", "s1", "--sessions", str(harness.sessions))

    assert result.code == 2
    assert "query is longer" in result.err
    assert not (harness.sessions / "s1.jsonl").exists()


def test_ask_limit_narrows_the_window(harness: Harness) -> None:
    harness.write("act.txt", "Акт подписан директором. Оплата произведена.")
    harness.run("index", str(harness.tmp / "act.txt"))

    answer = harness.run("ask", "кто подписал", "--limit", "1", "--json").body["answer"]

    assert len(answer["citations"]) == 1, "the answerer must see the requested window"


def test_ask_accepts_the_short_k_alias(harness: Harness) -> None:
    harness.write("act.txt", "Акт подписан директором. Оплата произведена.")
    harness.run("index", str(harness.tmp / "act.txt"))

    result = harness.run("ask", "акт", "-k", "1", "--json")

    assert result.code == 0
    assert len(result.body["answer"]["citations"]) == 1


def test_ask_limit_is_bounded(harness: Harness) -> None:
    with pytest.raises(SystemExit) as raised:
        harness.run("ask", "акт", "--limit", "0")

    assert raised.value.code == 2


def test_quiet_silences_narration_but_not_the_result(harness: Harness) -> None:
    harness.write("act.txt", "Текст.")
    harness.run("index", str(harness.tmp / "act.txt"))

    result = harness.run("index", str(harness.tmp / "act.txt"), "-q")

    assert result.code == 0
    assert result.out
    assert result.err == ""
