"""Unit tests for `QualityTicketService`, live KB replenishment, 0600 files, and SFT export."""

from __future__ import annotations

import json
import stat
from pathlib import Path

from ocrrag_core import Answer, Registry, Turn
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
    PipelineService,
    QualityTicketCreateRequest,
    QualityTicketResolveRequest,
    QualityTicketService,
    maybe_escalate_ticket,
)

SPEC = """
version: "2"
corpus: quality_loop
corpus_version: v1
options:
  chunk: {max_tokens: 512, min_tokens: 1}
stages:
  - {port: connector, plugin: fake}
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""


async def test_escalation_mints_ticket_and_specialist_resolution_updates_live_kb(
    tmp_path: Path,
) -> None:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    registry = Registry()
    registry.register_instance(
        "connector",
        FakeConnector({"reg.txt": "1.1. Первичный скоринг сделки ведёт АМ.".encode()}),
    )
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())

    tickets = QualityTicketService(tmp_path / "tickets", kb_dir=tmp_path / "quality_kb")
    async with await PipelineService.open(
        spec,
        registry=registry,
        uploads_root=tmp_path / "uploads",
        page_cache_root=tmp_path / "pages",
        layouts_path=tmp_path / "layouts.json",
    ) as service:
        reports = await service.ingest_corpus(LOCAL_PRINCIPAL)
        reg_doc_id = reports[0].document_id

        escalated = await maybe_escalate_ticket(
            tickets,
            LOCAL_PRINCIPAL,
            "sess-01",
            "Каков SLA согласования нестандартного договора в ТехД?",
            (Turn(role="user", text="Подскажите по Технической дирекции"),),
            Answer(
                text="В регламенте ТехД не указан SLA нестандартного договора.",
                refused=True,
                attrs={"decision": "escalate", "missing_topic": "SLA нестандартного договора ТехД"},
            ),
        )
        assert escalated.attrs["ticket_number"] == "СК-0001"
        assert "№СК-0001" in escalated.text

        # Verify 0600 private permissions on tickets.json and outbox preview
        store_mode = stat.S_IMODE((tmp_path / "tickets" / "tickets.json").stat().st_mode)
        outbox_mode = stat.S_IMODE(
            (tmp_path / "tickets" / "outbox" / "sk-0001.json").stat().st_mode
        )
        assert store_mode == 0o600
        assert outbox_mode == 0o600

        # Specialist resolves the ticket and links it to the regulation document
        resolved = await tickets.resolve(
            LOCAL_PRINCIPAL,
            service,
            "sk-0001",
            QualityTicketResolveRequest(
                specialist_answer=(
                    "SLA согласования нестандартного договора в Технической дирекции "
                    "составляет 3 рабочих дня с момента регистрации заявки в СЭД."
                ),
                regulation_document_id=reg_doc_id,
                regulation_title="Организация проектной деятельности Тех дирекции",
                section_ref="Раздел 7. Подписание договора с Заказчиком",
            ),
        )
        assert resolved.status == "resolved"
        assert resolved.ruling_document_id

        # Immediately searchable in the live corpus!
        hits = await service.search(
            LOCAL_PRINCIPAL,
            "рабочих дня регистрации заявки в СЭД",
            k=5,
        )
        assert any("3 рабочих" in h.snippet for h in hits)
        assert any(h.document_id == resolved.ruling_document_id for h in hits)
        chunks_view = await service.document_chunks(LOCAL_PRINCIPAL, resolved.ruling_document_id)
        assert any("3 рабочих дня" in ch.text for ch in chunks_view.chunks)

        # SFT JSONL export contains ChatML dialogue
        sft = await tickets.export_sft_jsonl(LOCAL_PRINCIPAL)
        row = json.loads(sft.strip())
        assert row["ticket_number"] == "СК-0001"
        assert row["regulation_document_id"] == reg_doc_id
        assert row["messages"][-1]["role"] == "assistant"
        assert "3 рабочих дня" in row["messages"][-1]["content"]


async def test_manual_ticket_creation_persists_email_preview(tmp_path: Path) -> None:
    tickets = QualityTicketService(tmp_path / "tickets", email_to="quality-desk@softline.example")
    created = await tickets.create(
        LOCAL_PRINCIPAL,
        QualityTicketCreateRequest(
            question="Как оформить командировку на проект?",
            topic="Оформление командировок",
        ),
    )
    assert created.number == "СК-0001"
    assert created.email_to == "quality-desk@softline.example"
    assert created.email_subject == "[Служба качества №СК-0001] Оформление командировок"
    page = await tickets.list_tickets(LOCAL_PRINCIPAL)
    assert page.open_count == 1
    assert page.resolved_count == 0
