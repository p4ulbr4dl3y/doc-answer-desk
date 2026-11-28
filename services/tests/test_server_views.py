"""Unit and service tests for server-computed views (evidence, tables, outline, find, errors)."""

from __future__ import annotations

from pathlib import Path

from ocrrag_core import (
    Answer,
    AnswerPart,
    BBox,
    Block,
    Citation,
    Page,
    PermanentError,
    TransientError,
    file_label,
    parse_tables,
    registry_with,
)
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_services import (
    LOCAL_PRINCIPAL,
    LayoutStore,
    PipelineService,
    present_answer,
    present_citation,
    present_message,
)
from ocrrag_services.evidence import analyze_table_rows, clean_prose, evidence_overlap
from ocrrag_services.jobs import JobErrorCode, classify_job_error
from ocrrag_services.page_views import TableView, document_outline
from ocrrag_services.session_views import to_message
from ocrrag_session_jsonl import AssistantMessage

_SPEC = """
version: "2"
corpus: test
corpus_version: v1
stages:
  - {port: connector, plugin: fake}
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""


def test_evidence_overlap_filters_russian_stopwords_and_computes_spans() -> None:
    spans, terms, empty, trivial = evidence_overlap(
        "Оплата по договору осуществляется в размере 1500 рублей.",
        "По условиям договора оплата составила 1500 рублей за период.",
    )
    assert spans
    assert not empty
    assert not trivial
    assert "оплата" in terms
    assert "договора" in terms
    assert "1500" in terms
    assert "по" not in terms


def test_present_citation_and_legacy_answer_body_resolution() -> None:
    cit = Citation(
        document_id="doc-1",
        chunk_id="c1",
        page_from=0,
        page_to=0,
        snippet="Стоимость работ (обрезано) составила 500 руб.",
        source="/tmp/upload/report-0123abcd.pdf",
        claim="Стоимость составила 500 руб.",
        document_title="Отчёт",
        page_count=2,
    )
    answer = Answer(
        text="Стоимость [c1] равна 500 руб .",
        citations=(cit,),
        attrs={"hits_truncated": "2"},
    )
    view = present_answer(answer)
    assert view.fragments_cut is True
    assert view.citations[0].file_label == file_label(cit.source)
    assert view.citations[0].evidence_spans
    assert [part.kind for part in view.body] == ["text", "citation", "text"]
    assert view.body[0].text == "Стоимость "
    assert view.body[1].number == 1
    assert view.body[2].text == "равна 500 руб."

    old_msg = to_message(
        AssistantMessage(
            seq=2,
            text="Ответ [c1] готов .",
            ts="2026-01-01T00:00:00Z",
            citations=(cit,),
            body=(
                AnswerPart(kind="text", text="Ответ "),
                AnswerPart(kind="citation", number=1),
                AnswerPart(kind="text", text=" готов ."),
            ),
        )
    )
    msg_view = present_message(old_msg)
    assert msg_view.citations[0] == present_citation(cit)
    assert msg_view.body[-1].text == "готов."
    assert clean_prose("Текст , с пробелом .") == "Текст, с пробелом."


def test_legacy_answer_body_does_not_double_the_full_stop_of_a_drawn_marker() -> None:
    # The live path splits raw prose at resolved markers, and the model ends the sentence
    # on both sides of one — «…Компании. [c1].». The right-hand copy goes; a lone trailing
    # mark goes together with its part instead of reaching the reader as a dot on its own.
    cit = Citation(
        document_id="doc-1",
        chunk_id="c1",
        page_from=0,
        page_to=0,
        snippet="Условия согласованы.",
        source="/tmp/upload/report-0123abcd.pdf",
        claim="Условия согласованы.",
        document_title="Отчёт",
        page_count=2,
    )
    view = present_answer(
        Answer(
            text="Условия согласованы внутри Компании. [c1]. Дополнительно ничего не нужно. [c1].",
            citations=(cit,),
            attrs={},
        )
    )
    assert [part.kind for part in view.body] == ["text", "citation", "text", "citation"]
    assert "".join(part.text for part in view.body) == (
        "Условия согласованы внутри Компании.  Дополнительно ничего не нужно. "
    )


def test_table_view_and_analysis_handles_totals_aligns_and_numeric_cells() -> None:
    rows = [
        [("Показатель", 1, 1, True), ("Сумма, млн руб.", 1, 1, True)],
        [("Выручка от реализации основной продукции", 1, 1, False), ("1 250,5", 1, 1, False)],
        [("Итого", 1, 1, False), ("1 250,5", 1, 1, False)],
    ]
    view = TableView.from_table_rows(rows)
    assert view.has_header is True
    assert view.total_rows == (2,)
    assert view.column_aligns == ("left", "right")
    assert view.column_kinds == ("flow", "hug")
    assert view.slack_column == 0
    assert view.rows[1].cells[1].numeric is True

    analysis = analyze_table_rows(rows)
    assert analysis.has_header is True
    assert analysis.total_rows == (2,)


def test_outline_levels_and_leading_title_suppression() -> None:
    pages = (
        Page(
            index=0,
            width=1000,
            height=1000,
            blocks=(
                Block(
                    id="b0",
                    type="title",
                    text="Годовой отчёт",
                    bbox=BBox(x0=0, y0=50, x1=500, y1=90),
                ),
                Block(
                    id="b1",
                    type="title",
                    text="Глава 1",
                    bbox=BBox(x0=0, y0=120, x1=400, y1=180),
                ),
                Block(
                    id="b2",
                    type="title",
                    text="Раздел 1.1",
                    bbox=BBox(x0=0, y0=200, x1=400, y1=225),
                ),
                Block(
                    id="b3",
                    type="title",
                    text="Раздел 1.2",
                    bbox=BBox(x0=0, y0=300, x1=400, y1=325),
                ),
                Block(
                    id="b4",
                    type="title",
                    text="Раздел 1.3",
                    bbox=BBox(x0=0, y0=400, x1=400, y1=425),
                ),
                Block(
                    id="b5",
                    type="title",
                    text="Раздел 1.4",
                    bbox=BBox(x0=0, y0=500, x1=400, y1=525),
                ),
                Block(
                    id="b6",
                    type="title",
                    text="Раздел 1.5",
                    bbox=BBox(x0=0, y0=600, x1=400, y1=625),
                ),
                Block(
                    id="b7",
                    type="title",
                    text="Раздел 1.6",
                    bbox=BBox(x0=0, y0=700, x1=400, y1=725),
                ),
                Block(
                    id="b8",
                    type="title",
                    text="Раздел 1.7",
                    bbox=BBox(x0=0, y0=800, x1=400, y1=825),
                ),
            ),
        ),
    )
    entries, leading = document_outline(pages, "Годовой отчёт")
    assert leading == "b0"
    assert entries[0].block_id == "b1"
    assert entries[0].level == 1
    assert entries[1].level == 2


def test_job_error_classification_maps_exceptions_and_legacy_strings() -> None:
    assert (
        classify_job_error(exc=PermanentError("File is encrypted"))
        == JobErrorCode.password_protected
    )
    assert classify_job_error(exc=TransientError("timeout")) == JobErrorCode.transient
    assert classify_job_error("Unsupported media type") == JobErrorCode.unsupported_format
    assert classify_job_error("interrupted 3 times, not retrying") == JobErrorCode.interrupted
    assert classify_job_error("internal error: OSError") == JobErrorCode.internal
    assert classify_job_error("ConfigError: custom") == JobErrorCode.unknown


class _RichOcr(FakeOcr):
    async def to_document(self, raw):  # type: ignore[no-untyped-def]
        doc = await super().to_document(raw)
        page = Page(
            index=0,
            width=100,
            height=100,
            blocks=(
                Block(id="t0", type="title", text="Акт сверки"),
                Block(id="p0", type="text", text="Сумма задолженности 42 рубля."),
                Block(
                    id="tb0",
                    type="table",
                    text="<table><tr><th>Услуга</th><th>Цена</th></tr><tr><td>Аренда</td><td>42</td></tr></table>",
                    tables=parse_tables(
                        "<table><tr><th>Услуга</th><th>Цена</th></tr>"
                        "<tr><td>Аренда</td><td>42</td></tr></table>"
                    ),
                ),
            ),
        )
        return doc.model_copy(
            update={
                "title": "Акт сверки",
                "title_source": "ocr",
                "media_type": "text/plain",
                "pages": (page,),
            }
        )


async def test_document_find_outline_total_pages_and_relevance_sort(tmp_path: Path) -> None:
    a = tmp_path / "alpha.txt"
    b = tmp_path / "beta.txt"
    a.write_text("alpha", encoding="utf-8")
    b.write_text("beta", encoding="utf-8")

    spec = tmp_path / "pipeline.yaml"
    spec.write_text(_SPEC, encoding="utf-8")
    reg = registry_with(
        {
            "connector": {"fake": FakeConnector},
            "ocr": {"fake": _RichOcr},
            "chunker": {"fake": FakeChunker},
            "embedder": {"fake": FakeEmbedder},
            "store": {"fake": FakeStore},
            "answerer": {"fake": FakeAnswerer},
        }
    )

    async with await PipelineService.open(
        spec,
        registry=reg,
        blobs=tmp_path / "blobs",
        layouts=LayoutStore(tmp_path / "layouts.json"),
    ) as svc:
        reports = await svc.ingest_paths(LOCAL_PRINCIPAL, [a, b])
        doc_id = reports[0].document_id
        await svc.update_document_meta(LOCAL_PRINCIPAL, doc_id, title="Акт сверки")
        page = await svc.document_page(LOCAL_PRINCIPAL, q="beta", sort="relevance")
        assert page.total_pages >= 1
        assert len(page.documents) == 1
        assert page.documents[0].file_label == "beta.txt"

        pages = await svc.document_pages(
            LOCAL_PRINCIPAL,
            doc_id,
            page_from=0,
            page_to=0,
            include_markup=False,
            include_outline=True,
        )
        assert pages.has_scan is False
        assert pages.leading_title_block_id == "t0"
        assert pages.pages[0].blocks[1].text == ""

        found = await svc.document_find(LOCAL_PRINCIPAL, doc_id, "аренд")
        assert found.total == 1
        assert found.matches[0].block_id == "tb0"
        assert found.matches[0].row == 1
        assert "аренда" in found.terms
