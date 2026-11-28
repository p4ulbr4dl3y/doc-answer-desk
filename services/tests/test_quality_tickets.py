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
from ocrrag_lib_fsutil import modes_enforced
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
        assert store_mode == 0o600 or not modes_enforced()
        assert outbox_mode == 0o600 or not modes_enforced()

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


def test_original_question_opens_the_clarification_chain() -> None:
    from ocrrag_core import Citation
    from ocrrag_services.quality_tickets import original_question

    chain = (
        Turn(role="user", text="Кто назначает руководителя проекта на этапе реализации?"),
        Turn(role="assistant", text="Уточните, пожалуйста, подразделение?"),
        Turn(role="user", text="Не знаю, подразделение любое"),
        Turn(role="assistant", text="О каком подразделении идёт речь?"),
    )
    assert (
        original_question(chain, "Затрудняюсь ответить")
        == "Кто назначает руководителя проекта на этапе реализации?"
    )
    # A first question with no clarification behind it is the question itself.
    assert original_question((), "Каков SLA?") == "Каков SLA?"
    # An earlier unanswered message is not part of the chain.
    assert (
        original_question((Turn(role="user", text="Подскажите по ТехД"),), "Каков SLA?")
        == "Каков SLA?"
    )
    # A grounded answer closes the previous chain.
    cited = Turn(
        role="assistant",
        text="Скоринг ведёт АМ [c1].",
        citations=(Citation(chunk_id="c1", document_id="d1", page_from=1, page_to=1, snippet=""),),
    )
    after = (*chain[:2], Turn(role="user", text="ТехД"), cited)
    assert original_question(after, "А срок?") == "А срок?"


async def test_repeated_question_reuses_the_open_ticket_and_sends_one_letter(
    tmp_path: Path,
) -> None:
    root = tmp_path / "tickets"
    tickets = QualityTicketService(root)
    first = await tickets.create(
        LOCAL_PRINCIPAL, QualityTicketCreateRequest(question="Каков срок согласования SLA?")
    )
    again = await tickets.create(
        LOCAL_PRINCIPAL, QualityTicketCreateRequest(question="  каков СРОК согласования sla  ")
    )
    other = await tickets.create(
        LOCAL_PRINCIPAL, QualityTicketCreateRequest(question="Каков срок оплаты?")
    )
    assert again.number == first.number == "СК-0001"
    assert other.number == "СК-0002"
    assert sorted(p.name for p in (root / "outbox").iterdir()) == ["sk-0001.json", "sk-0002.json"]


async def test_escalation_after_clarifications_files_the_original_question(
    tmp_path: Path,
) -> None:
    tickets = QualityTicketService(tmp_path / "tickets")
    chain = (
        Turn(role="user", text="Кто назначает руководителя проекта на этапе реализации?"),
        Turn(role="assistant", text="Уточните, пожалуйста, подразделение?"),
    )
    escalated = await maybe_escalate_ticket(
        tickets,
        LOCAL_PRINCIPAL,
        "s1",
        "Затрудняюсь ответить",
        chain,
        Answer(text="Однозначного ответа нет.", refused=True, attrs={"decision": "escalate"}),
    )
    ticket = await tickets.get_ticket(LOCAL_PRINCIPAL, escalated.attrs["ticket_id"])
    assert ticket.question == "Кто назначает руководителя проекта на этапе реализации?"
    assert ticket.dialogue[-1].text == "Затрудняюсь ответить"


async def test_a_failing_ticket_store_does_not_fail_the_escalation(tmp_path: Path) -> None:
    root = tmp_path / "tickets"
    root.mkdir(parents=True)
    (root / "tickets.json").write_text('{"truncated": ', encoding="utf-8")
    answer = Answer(
        text="В действующих регламентах нет ответа.",
        refused=True,
        attrs={"decision": "escalate"},
    )
    escalated = await maybe_escalate_ticket(
        QualityTicketService(root), LOCAL_PRINCIPAL, None, "Вопрос?", (), answer
    )
    assert escalated.text == answer.text
    assert escalated.refused is True
    assert escalated.attrs["ticket_error"] == "StoreUnavailable"
    assert "ticket_number" not in escalated.attrs


async def test_concurrent_resolves_publish_exactly_one_ruling(tmp_path: Path) -> None:
    import anyio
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
        ingested: list[str] = []
        real_ingest = service.ingest_upload

        async def counting_ingest(*args, **kwargs):  # noqa: ANN002, ANN003
            ingested.append(kwargs.get("name", ""))
            return await real_ingest(*args, **kwargs)

        service.ingest_upload = counting_ingest  # type: ignore[method-assign]
        outcomes: list[str] = []

        async def publish(tag: str) -> None:
            body = QualityTicketResolveRequest(specialist_answer=f"[{tag}] Три рабочих дня.")
            try:
                await tickets.resolve(LOCAL_PRINCIPAL, service, created.id, body)
                outcomes.append("published")
            except TicketAlreadyResolved:
                outcomes.append("conflict")

        async with anyio.create_task_group() as tg:
            tg.start_soon(publish, "A")
            tg.start_soon(publish, "B")

        assert sorted(outcomes) == ["conflict", "published"]
        assert len(ingested) == 1, "the losing publish must not leave a ruling in the corpus"


async def test_one_ruling_closes_the_open_twins_of_its_question(tmp_path: Path) -> None:
    """Two employees asked the same thing: one ruling answers both, published once."""
    from ocrrag_services import Principal

    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    registry = Registry()
    registry.register_instance("connector", FakeConnector({"reg.txt": b"1.1. reg"}))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    alice = Principal(subject="alice", scopes=frozenset({"ask"}), kind="token")
    bob = Principal(subject="bob", scopes=frozenset({"ask"}), kind="token")
    tickets = QualityTicketService(tmp_path / "tickets", kb_dir=tmp_path / "quality_kb")
    async with await PipelineService.open(
        spec,
        registry=registry,
        uploads_root=tmp_path / "uploads",
        page_cache_root=tmp_path / "pages",
        layouts_path=tmp_path / "layouts.json",
    ) as service:
        first = await tickets.create(
            alice, QualityTicketCreateRequest(question="Каков SLA облака?")
        )
        twin = await tickets.create(bob, QualityTicketCreateRequest(question="каков  SLA облака"))
        other = await tickets.create(
            bob, QualityTicketCreateRequest(question="Кто платит суточные?")
        )
        assert len({first.id, twin.id, other.id}) == 3

        resolved = await tickets.resolve(
            LOCAL_PRINCIPAL,
            service,
            first.id,
            QualityTicketResolveRequest(specialist_answer="SLA согласует Архитектурный комитет."),
        )

        closed = await tickets.get_ticket(LOCAL_PRINCIPAL, twin.id)
        assert closed.status == "resolved"
        assert closed.specialist_answer == resolved.specialist_answer
        assert closed.ruling_document_id == resolved.ruling_document_id != ""
        assert (await tickets.get_ticket(LOCAL_PRINCIPAL, other.id)).status == "open"
        # One training example for the question, not one per twin.
        sft = await tickets.export_sft_jsonl(LOCAL_PRINCIPAL)
        assert len(sft.splitlines()) == 1
        # One ruling in the knowledge base, not one per twin.
        assert sorted(p.name for p in (tmp_path / "quality_kb").glob("*.md")) == [f"{first.id}.md"]


async def test_an_unreadable_journal_falls_back_to_the_ticket_snapshot(tmp_path: Path) -> None:
    """`/dialogue` answered 500 when the session journal could not be parsed."""
    from ocrrag_services import TicketTurnView
    from ocrrag_session_jsonl import SessionCorrupt

    class BrokenLog:
        async def history(self, session_id: str, *, limit: int = 10) -> tuple[Turn, ...]:
            raise SessionCorrupt(f"bad line in {session_id}")

    tickets = QualityTicketService(tmp_path / "tickets", log=BrokenLog())
    snapshot = (TicketTurnView(role="user", text="Каков SLA облака?"),)
    ticket = await tickets.create(
        LOCAL_PRINCIPAL,
        QualityTicketCreateRequest(
            question="Каков SLA облака?", session_id="s-1", dialogue=snapshot
        ),
    )
    assert await tickets.dialogue(LOCAL_PRINCIPAL, ticket.id) == snapshot


async def test_a_repeated_hand_off_in_one_dialogue_opens_no_second_ticket(tmp_path: Path) -> None:
    """«Затрудняюсь ответить» after the escalation names the ticket already open, instead of
    opening one titled with the reply."""
    tickets = QualityTicketService(tmp_path / "tickets")
    first = await maybe_escalate_ticket(
        tickets,
        LOCAL_PRINCIPAL,
        "s-1",
        "Кто назначает РП на этапе реализации?",
        (),
        Answer(text="Не могу.", refused=True, attrs={"decision": "escalate"}),
    )
    repeat = Answer(
        text="Однозначного ответа дать не могу.",
        refused=True,
        attrs={"decision": "escalate", "escalation": "repeat"},
    )
    out = await maybe_escalate_ticket(
        tickets, LOCAL_PRINCIPAL, "s-1", "Затрудняюсь ответить", (), repeat
    )
    assert out.attrs["ticket_number"] == first.attrs["ticket_number"]
    page = await tickets.list_tickets(LOCAL_PRINCIPAL)
    assert page.open_count == 1
    assert page.items[0].question == "Кто назначает РП на этапе реализации?"
