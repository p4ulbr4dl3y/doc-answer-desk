"""Unit tests for `QualityTicketService`, live KB replenishment, 0600 files, and SFT export."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest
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
        # The ticket is a fact about the turn, not a sentence of the answer: the answerer's
        # words survive whole and the UI draws the number from `attrs` (see
        # `docs/design/journal.md`). The prose used to carry «Создан запрос №СК-0001…» and
        # printed the number twice, once in a card and once in the sentence.
        assert escalated.text == "В регламенте ТехД не указан SLA нестандартного договора."
        assert escalated.attrs["ticket_email_to"] == "quality@softline.example"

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


async def test_ticket_numbers_are_never_reissued(tmp_path: Path) -> None:
    """`len(rows) + 1` gave a second ticket an existing number once a row was dropped.

    A number is what a person quotes on the phone, and the letter to the Service carries it:
    two tickets with one `№СК-…` is a wrong answer at the desk, not a display bug.
    """
    root = tmp_path / "tickets"
    tickets = QualityTicketService(root)
    first = await tickets.create(LOCAL_PRINCIPAL, QualityTicketCreateRequest(question="Первый?"))
    second = await tickets.create(LOCAL_PRINCIPAL, QualityTicketCreateRequest(question="Второй?"))
    assert (first.number, second.number) == ("СК-0001", "СК-0002")

    # Someone drops the first row from the store (an operator, an older build, a restore).
    stored = json.loads((root / "tickets.json").read_text(encoding="utf-8"))
    (root / "tickets.json").write_text(
        json.dumps([row for row in stored if row["id"] != first.id], ensure_ascii=False),
        encoding="utf-8",
    )

    third = await tickets.create(LOCAL_PRINCIPAL, QualityTicketCreateRequest(question="Третий?"))
    assert third.number == "СК-0003", "a dropped ticket must not free its number for reuse"


async def test_unreadable_store_is_an_error_not_an_empty_archive(tmp_path: Path) -> None:
    """A half-written store read as empty re-numbered the next ticket over a live record."""
    from ocrrag_core import StoreUnavailable

    root = tmp_path / "tickets"
    root.mkdir(parents=True, mode=0o700)
    (root / "tickets.json").write_text('{"truncated": ', encoding="utf-8")
    tickets = QualityTicketService(root)

    with pytest.raises(StoreUnavailable):
        await tickets.create(LOCAL_PRINCIPAL, QualityTicketCreateRequest(question="Вопрос?"))


async def test_resolving_twice_does_not_publish_a_second_ruling(tmp_path: Path) -> None:
    """One question, one ruling: two documents answering it would split the citations."""
    from ocrrag_services import TicketAlreadyResolved

    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    registry = Registry()
    registry.register_instance(
        "connector", FakeConnector({"reg.txt": "1.1. Скоринг ведёт АМ.".encode()})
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
        created = await tickets.create(
            LOCAL_PRINCIPAL, QualityTicketCreateRequest(question="Какой SLA у нестандартного?")
        )
        body = QualityTicketResolveRequest(
            specialist_answer="Нестандартный SLA согласуется три рабочих дня.",
            section_ref="п. 2.1",
        )
        resolved = await tickets.resolve(LOCAL_PRINCIPAL, service, created.id, body)
        assert resolved.ruling_document_id

        with pytest.raises(TicketAlreadyResolved):
            await tickets.resolve(LOCAL_PRINCIPAL, service, created.id, body)

        # The store still names the first ruling, and the corpus holds one document for it.
        page = await tickets.list_tickets(LOCAL_PRINCIPAL)
        assert page.resolved_count == 1
        assert page.items[0].ruling_document_id == resolved.ruling_document_id


async def test_ruling_is_public_across_tenants_when_tenancy_is_multi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Quality Service ruling must be visible to every employee under `OCRAG_TENANCY=multi`."""
    from ocrrag_services import Principal

    monkeypatch.setenv("OCRAG_TENANCY", "multi")
    monkeypatch.setenv("OCRAG_TENANCY_RLS", "off")

    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    registry = Registry()
    registry.register_instance(
        "connector", FakeConnector({"reg.txt": "1.1. Первичный скоринг ведёт АМ.".encode()})
    )
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())

    specialist = Principal(
        subject="specialist:quality",
        kind="token",
        scopes=frozenset({"feedback:read", "ingest"}),
    )
    employee = Principal(
        subject="employee:alice",
        kind="token",
        scopes=frozenset({"ask", "search"}),
    )
    tickets = QualityTicketService(tmp_path / "tickets")
    async with await PipelineService.open(
        spec,
        registry=registry,
        uploads_root=tmp_path / "uploads",
        page_cache_root=tmp_path / "pages",
        layouts_path=tmp_path / "layouts.json",
    ) as service:
        created = await tickets.create(
            employee, QualityTicketCreateRequest(question="Каков срок согласования SLA?")
        )
        resolved = await tickets.resolve(
            specialist,
            service,
            created.id,
            QualityTicketResolveRequest(
                specialist_answer="Нестандартный SLA согласуется в течение трёх рабочих дней.",
                section_ref="п. 6.8",
            ),
        )
        assert resolved.ruling_document_id

        # Another employee (not the specialist and not corpus:admin) finds and reads the ruling.
        hits = await service.search(employee, "трёх рабочих дней", k=5)
        assert any(h.document_id == resolved.ruling_document_id for h in hits)
        chunks = await service.document_chunks(employee, resolved.ruling_document_id)
        assert any("трёх рабочих дней" in ch.text for ch in chunks.chunks)


async def test_quality_kb_dir_env_and_email_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kb_dir = tmp_path / "custom_kb"
    monkeypatch.setenv("OCRAG_QUALITY_KB_DIR", str(kb_dir))
    monkeypatch.setenv("OCRAG_QUALITY_EMAIL_TO", "desk-to@softline.example")
    tickets = QualityTicketService(tmp_path / "tickets")
    created = await tickets.create(
        LOCAL_PRINCIPAL, QualityTicketCreateRequest(question="Где найти шаблон?")
    )
    assert created.email_to == "desk-to@softline.example"
    assert tickets._kb_dir == kb_dir
