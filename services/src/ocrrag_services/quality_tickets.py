"""Quality Service (`Служба качества`) escalation tickets, email preview/SMTP, and HITL KB loop."""

from __future__ import annotations

import json
import logging
import os
import smtplib
from collections.abc import Sequence
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

import anyio
from ocrrag_core import Answer, ConfigError, Turn
from ocrrag_lib_fsutil import ensure_private_dir, write_private_text
from pydantic import Field

from .models import ServiceModel
from .principal import Principal

if TYPE_CHECKING:
    from .service import PipelineService

log = logging.getLogger(__name__)

TicketStatus = Literal["open", "resolved"]
EmailDelivery = Literal["outbox", "smtp"]

DEFAULT_QUALITY_EMAIL_TO: Final[str] = "quality@softline.example"
DEFAULT_QUALITY_EMAIL_FROM: Final[str] = "ai-assistant@softline.example"
DEFAULT_QUALITY_KB_ROOT: Final[Path] = Path("data/quality_kb")
SFT_SYSTEM_PROMPT: Final[str] = (
    "Ты — официальный ИИ-консультант Службы качества Компании по корпоративным регламентам. "
    "Отвечай строго по нормативным документам и официальным разъяснениям Службы качества."
)


class QualityTicketNotFound(Exception):
    """Ticket id does not exist or is not visible to the caller."""


class TicketTurnView(ServiceModel):
    role: Literal["user", "assistant"]
    text: str


class QualityTicket(ServiceModel):
    id: str
    number: str
    status: TicketStatus
    topic: str
    question: str
    assistant_note: str = ""
    session_id: str | None = None
    dialogue: tuple[TicketTurnView, ...] = ()
    created_by: str
    created_at: str
    email_to: str
    email_subject: str
    email_body: str
    email_delivery: EmailDelivery = "outbox"
    specialist_answer: str = ""
    regulation_document_id: str = ""
    regulation_title: str = ""
    section_ref: str = ""
    ruling_document_id: str = ""
    resolved_by: str = ""
    resolved_at: str = ""


class QualityTicketPage(ServiceModel):
    items: tuple[QualityTicket, ...]
    open_count: int = 0
    resolved_count: int = 0


class QualityTicketCreateRequest(ServiceModel):
    question: str = Field(min_length=1, max_length=4000)
    topic: str = Field(default="", max_length=200)
    assistant_note: str = Field(default="", max_length=4000)
    session_id: str | None = Field(default=None, max_length=120)
    dialogue: tuple[TicketTurnView, ...] = ()


class QualityTicketResolveRequest(ServiceModel):
    specialist_answer: str = Field(min_length=3, max_length=10000)
    regulation_document_id: str = Field(default="", max_length=120)
    regulation_title: str = Field(default="", max_length=300)
    section_ref: str = Field(default="", max_length=200)


def _format_email_body(
    *,
    number: str,
    topic: str,
    question: str,
    assistant_note: str,
    session_id: str | None,
    dialogue: Sequence[TicketTurnView],
    created_by: str,
    created_at: str,
) -> str:
    lines = [
        "Здравствуйте, коллеги из Службы качества!",
        "",
        f"Зарегистрировано автоматическое обращение №{number} из ИИ-ассистента по регламентам.",
        f"Тема: {topic}",
        f"Инициатор: {created_by}",
        f"Дата и время (UTC): {created_at}",
    ]
    if session_id:
        lines.append(f"Диалог: {session_id}")
    lines.extend(["", "Текущий вопрос сотрудника:", question.strip()])
    if assistant_note.strip():
        lines.extend(["", "Причина эскалации (анализ базы знаний):", assistant_note.strip()])
    if dialogue:
        lines.extend(["", "Контекст предшествующего диалога:"])
        for turn in dialogue[-6:]:
            speaker = "Сотрудник" if turn.role == "user" else "ИИ-консультант"
            lines.append(f"- {speaker}: {turn.text.strip()}")
    lines.extend(
        [
            "",
            "Пожалуйста, подготовьте официальное разъяснение в панели «Служба качества» — "
            "после публикации ответ автоматически пополнит поисковую базу знаний.",
        ]
    )
    return "\n".join(lines)


def _format_ruling_markdown(ticket: QualityTicket) -> str:
    reg_label = ticket.regulation_title or "Корпоративные регламенты Компании"
    sec_label = ticket.section_ref or f"Официальное разъяснение Службы качества №{ticket.number}"
    doc_ref = ticket.regulation_document_id or "общий раздел"
    return "\n".join(
        [
            f"# {reg_label} — Разъяснение Службы качества №{ticket.number}",
            "",
            f"## 1. {sec_label}",
            f"1.1. Связанный нормативный документ: {reg_label} (ID: {doc_ref}).",
            f"1.2. Тема обращения №{ticket.number}: {ticket.topic}.",
            f"1.3. Типовой вопрос сотрудника: {ticket.question.strip()}",
            f"1.4. Официальное правило и ответ Службы качества: {ticket.specialist_answer.strip()}",
            "",
        ]
    )


class QualityTicketService:
    """Owner-only (`0600`) ticket store + outbox/SMTP notifier + live KB ruling publisher."""

    def __init__(
        self,
        root: str | Path,
        *,
        kb_dir: str | Path | None = None,
        email_to: str | None = None,
    ) -> None:
        self._root = Path(root)
        self._store_path = self._root / "tickets.json"
        self._outbox_dir = self._root / "outbox"
        self._kb_dir = Path(kb_dir) if kb_dir is not None else (self._root / "kb_rulings")
        self._email_to = (
            email_to or os.environ.get("OCRAG_QUALITY_EMAIL_TO") or DEFAULT_QUALITY_EMAIL_TO
        )
        self._lock = anyio.Lock()

    def _load_sync(self) -> list[dict[str, Any]]:
        if not self._store_path.is_file():
            return []
        try:
            raw = json.loads(self._store_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return raw if isinstance(raw, list) else []

    def _save_sync(self, rows: list[dict[str, Any]]) -> None:
        ensure_private_dir(self._root)
        write_private_text(
            self._store_path,
            json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
        )

    def _deliver_email_sync(self, ticket: QualityTicket) -> EmailDelivery:
        ensure_private_dir(self._outbox_dir)
        outbox_file = self._outbox_dir / f"{ticket.id}.json"
        write_private_text(
            outbox_file,
            json.dumps(
                {
                    "ticket_id": ticket.id,
                    "ticket_number": ticket.number,
                    "to": ticket.email_to,
                    "subject": ticket.email_subject,
                    "body": ticket.email_body,
                    "created_at": ticket.created_at,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        )
        smtp_host = os.environ.get("OCRAG_QUALITY_SMTP_HOST", "").strip()
        if not smtp_host:
            return "outbox"
        smtp_port = int(os.environ.get("OCRAG_QUALITY_SMTP_PORT", "587"))
        msg = EmailMessage()
        msg["Subject"] = ticket.email_subject
        msg["From"] = os.environ.get("OCRAG_QUALITY_EMAIL_FROM", DEFAULT_QUALITY_EMAIL_FROM)
        msg["To"] = ticket.email_to
        msg.set_content(ticket.email_body)
        try:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as client:
                smtp_user = os.environ.get("OCRAG_QUALITY_SMTP_USER", "")
                smtp_pass = os.environ.get("OCRAG_QUALITY_SMTP_PASSWORD", "")
                if smtp_user and smtp_pass:
                    client.starttls()
                    client.login(smtp_user, smtp_pass)
                client.send_message(msg)
            return "smtp"
        except OSError as exc:
            log.warning("quality_tickets: SMTP delivery failed, kept in outbox: %s", exc)
            return "outbox"

    async def create(self, principal: Principal, data: QualityTicketCreateRequest) -> QualityTicket:
        principal.require("ask")
        async with self._lock:
            rows = await anyio.to_thread.run_sync(self._load_sync)
            seq = len(rows) + 1
            ticket_id = f"sk-{seq:04d}"
            number = f"СК-{seq:04d}"
            now_iso = datetime.now(UTC).isoformat()
            topic = (data.topic.strip() or " ".join(data.question.split())[:100]).strip()
            subject = f"[Служба качества №{number}] {topic}"
            body = _format_email_body(
                number=number,
                topic=topic,
                question=data.question,
                assistant_note=data.assistant_note,
                session_id=data.session_id,
                dialogue=data.dialogue,
                created_by=principal.subject,
                created_at=now_iso,
            )
            ticket = QualityTicket(
                id=ticket_id,
                number=number,
                status="open",
                topic=topic,
                question=data.question.strip(),
                assistant_note=data.assistant_note.strip(),
                session_id=data.session_id,
                dialogue=data.dialogue,
                created_by=principal.subject,
                created_at=now_iso,
                email_to=self._email_to,
                email_subject=subject,
                email_body=body,
            )
            delivery = await anyio.to_thread.run_sync(self._deliver_email_sync, ticket)
            if delivery != ticket.email_delivery:
                ticket = ticket.model_copy(update={"email_delivery": delivery})
            rows.append(ticket.model_dump(mode="json"))
            await anyio.to_thread.run_sync(self._save_sync, rows)
            return ticket

    async def list_tickets(
        self,
        principal: Principal,
        *,
        status: TicketStatus | None = None,
        limit: int = 50,
    ) -> QualityTicketPage:
        principal.require("feedback:read")
        if not 1 <= limit <= 200:
            raise ConfigError("limit must be between 1 and 200")
        rows = await anyio.to_thread.run_sync(self._load_sync)
        parsed = [QualityTicket.model_validate(r) for r in reversed(rows)]
        open_count = sum(1 for t in parsed if t.status == "open")
        resolved_count = sum(1 for t in parsed if t.status == "resolved")
        filtered = [t for t in parsed if status is None or t.status == status][:limit]
        return QualityTicketPage(
            items=tuple(filtered),
            open_count=open_count,
            resolved_count=resolved_count,
        )

    async def get_ticket(self, principal: Principal, ticket_id: str) -> QualityTicket:
        if not principal.allows("feedback:read"):
            principal.require("ask")
        rows = await anyio.to_thread.run_sync(self._load_sync)
        norm = ticket_id.strip().lower()
        for raw in rows:
            ticket = QualityTicket.model_validate(raw)
            if ticket.id.lower() == norm or ticket.number.lower() == norm:
                if principal.allows("feedback:read") or ticket.created_by == principal.subject:
                    return ticket
                raise QualityTicketNotFound(ticket_id)
        raise QualityTicketNotFound(ticket_id)

    async def resolve(
        self,
        principal: Principal,
        service: PipelineService,
        ticket_id: str,
        data: QualityTicketResolveRequest,
    ) -> QualityTicket:
        principal.require("feedback:read")
        principal.require("ingest")

        reg_title = data.regulation_title.strip()
        reg_id = data.regulation_document_id.strip()
        if reg_id and not reg_title:
            try:
                reg_title = await service.document_label(principal, reg_id)
            except Exception:
                reg_title = ""

        async with self._lock:
            rows = await anyio.to_thread.run_sync(self._load_sync)
            norm = ticket_id.strip().lower()
            target_idx = -1
            current: QualityTicket | None = None
            for idx, raw in enumerate(rows):
                cand = QualityTicket.model_validate(raw)
                if cand.id.lower() == norm or cand.number.lower() == norm:
                    target_idx = idx
                    current = cand
                    break
            if current is None:
                raise QualityTicketNotFound(ticket_id)

            updated = current.model_copy(
                update={
                    "status": "resolved",
                    "specialist_answer": data.specialist_answer.strip(),
                    "regulation_document_id": reg_id,
                    "regulation_title": reg_title,
                    "section_ref": data.section_ref.strip(),
                    "resolved_by": principal.subject,
                    "resolved_at": datetime.now(UTC).isoformat(),
                }
            )
            md_text = _format_ruling_markdown(updated)

            def _write_kb_file() -> None:
                ensure_private_dir(self._kb_dir)
                write_private_text(self._kb_dir / f"{updated.id}.md", md_text)

            await anyio.to_thread.run_sync(_write_kb_file)

            ruling_name = f"Разъяснение Службы качества №{updated.number}.md"
            ruling_title = (
                f"{reg_title} — Разъяснение №{updated.number}"
                if reg_title
                else f"Разъяснение Службы качества №{updated.number}: {updated.topic}"
            )
            staged = await service.stage_upload(
                principal, name=ruling_name, data=md_text.encode("utf-8")
            )
            report = await service.ingest_upload(
                principal, staged.upload_id, title=ruling_title, name=ruling_name
            )
            if report.document_id:
                meta_attrs: dict[str, str] = {
                    "kind": "quality_ruling",
                    "ticket_number": updated.number[:64],
                }
                if reg_id:
                    meta_attrs["linked_document_id"] = reg_id[:64]
                if reg_title:
                    meta_attrs["linked_regulation"] = reg_title[:64]
                await service.update_document_meta(
                    principal, report.document_id, title=ruling_title[:200], attrs=meta_attrs
                )
                updated = updated.model_copy(update={"ruling_document_id": report.document_id})

            rows[target_idx] = updated.model_dump(mode="json")
            await anyio.to_thread.run_sync(self._save_sync, rows)
            return updated

    async def export_sft_jsonl(self, principal: Principal) -> str:
        principal.require("feedback:read")
        rows = await anyio.to_thread.run_sync(self._load_sync)
        lines: list[str] = []
        for raw in rows:
            ticket = QualityTicket.model_validate(raw)
            if ticket.status != "resolved" or not ticket.specialist_answer.strip():
                continue
            messages: list[dict[str, str]] = [{"role": "system", "content": SFT_SYSTEM_PROMPT}]
            for turn in ticket.dialogue:
                messages.append({"role": turn.role, "content": turn.text})
            messages.append({"role": "user", "content": ticket.question})
            reg_prefix = (
                f"Согласно регламенту «{ticket.regulation_title}»"
                + (f" ({ticket.section_ref})" if ticket.section_ref else "")
                + f" и разъяснению Службы качества №{ticket.number}:\n"
                if ticket.regulation_title
                else f"Согласно разъяснению Службы качества №{ticket.number}:\n"
            )
            messages.append(
                {"role": "assistant", "content": f"{reg_prefix}{ticket.specialist_answer}"}
            )
            lines.append(
                json.dumps(
                    {
                        "ticket_id": ticket.id,
                        "ticket_number": ticket.number,
                        "regulation_document_id": ticket.regulation_document_id,
                        "regulation_title": ticket.regulation_title,
                        "ruling_document_id": ticket.ruling_document_id,
                        "messages": messages,
                    },
                    ensure_ascii=False,
                )
            )
        return "\n".join(lines) + ("\n" if lines else "")


async def maybe_escalate_ticket(
    tickets: QualityTicketService | None,
    principal: Principal,
    session_id: str | None,
    query: str,
    history: Sequence[Turn],
    answer: Answer,
) -> Answer:
    """Mint a `№СК-…` ticket automatically when an answerer returns `decision='escalate'`."""
    if tickets is None or answer.attrs.get("decision") != "escalate":
        return answer
    if answer.attrs.get("ticket_number"):
        return answer

    dialogue = tuple(TicketTurnView(role=t.role, text=t.text) for t in history[-6:])
    topic = answer.attrs.get("missing_topic", "").strip() or " ".join(query.split())[:100]
    ticket = await tickets.create(
        principal,
        QualityTicketCreateRequest(
            question=query,
            topic=topic,
            assistant_note=answer.text,
            session_id=session_id,
            dialogue=dialogue,
        ),
    )
    notice = (
        f"\n\nСоздан запрос №{ticket.number} в Службу качества "
        f"(уведомление направлено на {ticket.email_to})."
    )
    enriched_text = (
        answer.text if ticket.number in answer.text else f"{answer.text.rstrip()}{notice}"
    )
    enriched_attrs = {
        **answer.attrs,
        "ticket_id": ticket.id,
        "ticket_number": ticket.number,
        "ticket_email_to": ticket.email_to,
        "ticket_email_subject": ticket.email_subject,
    }
    return answer.model_copy(update={"text": enriched_text, "attrs": enriched_attrs})


__all__ = [
    "DEFAULT_QUALITY_EMAIL_TO",
    "DEFAULT_QUALITY_KB_ROOT",
    "EmailDelivery",
    "QualityTicket",
    "QualityTicketCreateRequest",
    "QualityTicketNotFound",
    "QualityTicketPage",
    "QualityTicketResolveRequest",
    "QualityTicketService",
    "TicketStatus",
    "TicketTurnView",
    "maybe_escalate_ticket",
]
