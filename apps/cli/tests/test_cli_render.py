"""Rendering is pure: given one view, one set of lines. No streams, no pipeline."""

from __future__ import annotations

from ocrrag_cli.render import (
    counted,
    document_name,
    document_row,
    hit_lines,
    pages,
    session_row,
    verdict_lines,
)
from ocrrag_core import Answer, Citation, EscalationInfo
from ocrrag_services import DocumentInfo, IngestReport, SearchHit, SessionInfo


def _hit(**overrides: object) -> SearchHit:
    payload = {
        "chunk_id": "c1:0",
        "document_id": "3f2c",
        "page_from": 2,
        "page_to": 3,
        "text": "Полный текст чанка, которого в строке быть не должно.",
        "score": 0.5,
        "score_kind": "cosine",
        "source": "data/corpus/акт.pdf",
        "snippet": "…окно вокруг совпадения…",
    }
    payload.update(overrides)
    return SearchHit(**payload)


def test_pages_are_one_based_and_collapse_a_single_page() -> None:
    assert pages(0, 0) == "p.1"
    assert pages(2, 3) == "p.3-4"


def test_the_row_quotes_the_server_window_not_the_whole_chunk() -> None:
    lines = hit_lines(1, _hit())

    assert "акт.pdf" in lines[0]
    assert "p.3-4" in lines[0]
    assert "score=0.5000" in lines[0]
    assert lines[1].strip() == "…окно вокруг совпадения…"
    assert "Полный текст" not in "".join(lines)


def test_the_name_prefers_a_title_then_a_file_name() -> None:
    assert document_name("Акт приёма", "act.pdf", "3f2c") == "Акт приёма"
    assert document_name("", "act.pdf", "3f2c") == "act.pdf"
    assert document_name("", "", "3f2c") == "3f2c"
    assert document_name("", "") == "?"


def test_a_row_prints_the_name_the_server_decided() -> None:
    """`display_name` is the rule (`ocrrag_core.titles`); the CLI does not re-derive it.

    A document named only by its OCR heading used to print the file name here and the
    heading in the browser — the same document, two names.
    """
    report = IngestReport(
        document_id="3f2c",
        source="ecology__mnr-gov-ru__act.pdf",
        pages=2,
        chunks=4,
        namespace="n",
        source_name="ecology__mnr-gov-ru__act.pdf",
        heading="АКТ проверки",
        display_name="АКТ проверки",
    )
    info = DocumentInfo(
        document_id="3f2c",
        chunks=4,
        page_from=0,
        page_to=1,
        source="ecology__mnr-gov-ru__act.pdf",
        source_name="ecology__mnr-gov-ru__act.pdf",
        heading="АКТ проверки",
        display_name=report.display_name,
    )

    assert report.display_name == "АКТ проверки"
    assert "АКТ проверки" in document_row(info)


def test_a_citation_without_a_source_falls_back_to_the_id() -> None:
    lines = hit_lines(1, _hit(source=""))

    assert lines[0].startswith("[1] 3f2c ")


def test_counts_read_like_english() -> None:
    assert counted(1, "document") == "1 document"
    assert counted(3, "document") == "3 documents"
    assert counted(0, "document") == "0 documents"
    assert counted(2, "entry", plural_word="entries") == "2 entries"


def test_verdicts_are_named_not_guessed() -> None:
    citation = Citation(document_id="d", chunk_id="c", page_from=0, page_to=0, snippet="s")

    refused = verdict_lines(Answer(text="нет", citations=(citation,), refused=True))
    unanswered = verdict_lines(Answer(text="да"))
    escalated = verdict_lines(
        Answer(
            text="да",
            escalation=EscalationInfo(answerer="deep", outcome="answered"),
        )
    )

    assert "refused: the corpus holds no answer" in refused[0]
    # `refused=None` is "nobody asked the model", so the CLI says nothing about it: a
    # guessed verdict line would be the fabric this renderer exists to avoid (ADR-0113).
    assert unanswered == []
    assert any("deep" in line for line in escalated)


def test_a_session_row_keeps_the_fields_a_person_scans() -> None:
    row = session_row(
        SessionInfo(
            session_id="s1",
            title="про акт",
            namespace="corpus",
            pipeline_hash="abc",
            model="m",
            started_at="2026-11-07T10:00:00Z",
        )
    )

    assert row.startswith("2026-11-07T10:00:00Z")
    assert "s1" in row
    assert "про акт" in row
