"""Quality Service (`Служба качества`) escalation tickets, email preview/SMTP, and HITL KB loop."""

from __future__ import annotations

import json
import logging
import os
import re
import smtplib
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import TYPE_CHECKING, Any

import anyio
from ocrrag_core import Answer, ConfigError, StoreUnavailable, Turn
from ocrrag_lib_fsutil import ensure_private_dir, write_private_text

from .principal import Principal
from .quality_letters import format_email_body, format_ruling_markdown
from .quality_tickets_models import (
    DEFAULT_QUALITY_EMAIL_FROM,
    DEFAULT_QUALITY_EMAIL_TO,
    DEFAULT_QUALITY_KB_ROOT,
    SFT_SYSTEM_PROMPT,
    EmailDelivery,
    QualityTicket,
    QualityTicketCreateRequest,
    QualityTicketNotFound,
    QualityTicketPage,
    QualityTicketResolveRequest,
    TicketAlreadyResolved,
    TicketStatus,
    TicketTurnView,
    sequence_of,
)

if TYPE_CHECKING:
    from .quality_tickets_pg import PgQualityTicketStore
    from .service import PipelineService

log = logging.getLogger(__name__)


def _next_sequence(rows: Sequence[dict[str, Any]]) -> int:
    """One past the highest number ever issued, not the length of the list.

    `len(rows) + 1` was the first version and it re-numbered a ticket the moment one was
    dropped from the store: two different questions ended up as `№СК-0003`, and the number is
    what a person quotes on the phone.
    """
    return max((sequence_of(str(row.get("id", ""))) for row in rows), default=0) + 1


def _single_line(value: str) -> str:
    """Collapse every run of whitespace, line breaks included, into one space."""
    return " ".join(value.split())


def _question_key(question: str) -> str:
    """Case-, punctuation- and spacing-insensitive identity of a question."""
    words = re.findall(r"[0-9a-zа-я]+", question.lower().replace("ё", "е"))
    return " ".join(words)


def _shorten_tag(value: str, limit: int = 64) -> str:
    """Fit a tag value into the attr bound without breaking a word in half.

    A hard cut prints «и цифр» and reads as a typo; a cut at the last space inside the
    bound plus an ellipsis reads as a shortening. Values that fit pass through, so ids
    and ticket numbers are unchanged. The bound still holds, ellipsis included.
    """
    text = value.strip()
    if len(text) <= limit:
        return text
    cut = text.rfind(" ", 0, limit)
    if cut <= 0:
        return text[: limit - 1] + "…"
    return text[:cut] + "…"


class _JsonTicketStore:
    """Owner-only (`0600`/`0700`) single-node JSON archive for Quality Service tickets."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._store_path = root / "tickets.json"
        self._lock = anyio.Lock()

    def _load_sync(self) -> list[dict[str, Any]]:
        if not self._store_path.is_file():
            return []
        try:
            raw = json.loads(self._store_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            # A half-written store is not an empty one. Reading it as empty numbered the next
            # ticket `№СК-0001` over a record that still existed, and the overwrite that
            # followed — the resolve save — took the archive with it. A transient error is
            # the honest answer: the caller may retry, and nobody gets a duplicate number.
            raise StoreUnavailable(
                f"quality ticket store {self._store_path} is unreadable: {exc}"
            ) from exc
        if not isinstance(raw, list):
            raise StoreUnavailable(f"quality ticket store {self._store_path} is not a list")
        return raw

    def _save_sync(self, rows: list[dict[str, Any]]) -> None:
        ensure_private_dir(self._root)
        write_private_text(
            self._store_path,
            json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
        )

    async def create_ticket(
        self,
        build_ticket: Callable[[int], QualityTicket],
        deliver: Callable[[QualityTicket], Awaitable[EmailDelivery]],
    ) -> QualityTicket:
        async with self._lock:
            rows = await anyio.to_thread.run_sync(self._load_sync)
            seq = _next_sequence(rows)
            ticket = build_ticket(seq)
            delivery = await deliver(ticket)
            if delivery != ticket.email_delivery:
                ticket = ticket.model_copy(update={"email_delivery": delivery})
            rows.append(ticket.model_dump(mode="json"))
            await anyio.to_thread.run_sync(self._save_sync, rows)
            return ticket

    async def list_tickets(
        self,
        *,
        status: TicketStatus | None,
        limit: int,
    ) -> QualityTicketPage:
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

    async def get_ticket(self, ticket_id: str) -> QualityTicket:
        rows = await anyio.to_thread.run_sync(self._load_sync)
        norm = ticket_id.strip().lower()
        for raw in rows:
            ticket = QualityTicket.model_validate(raw)
            if ticket.id.lower() == norm or ticket.number.lower() == norm:
                return ticket
        raise QualityTicketNotFound(ticket_id)

    async def check_open_for_resolve(self, ticket_id: str) -> QualityTicket:
        norm = ticket_id.strip().lower()
        async with self._lock:
            rows = await anyio.to_thread.run_sync(self._load_sync)
            current: QualityTicket | None = None
            for raw in rows:
                cand = QualityTicket.model_validate(raw)
                if cand.id.lower() == norm or cand.number.lower() == norm:
                    current = cand
                    break
            if current is None:
                raise QualityTicketNotFound(ticket_id)
            if current.status == "resolved" and current.ruling_document_id:
                raise TicketAlreadyResolved(current.number)
            return current

    async def commit_resolved(self, updated: QualityTicket) -> QualityTicket:
        norm = updated.id.strip().lower()
        row = updated.model_dump(mode="json")
        async with self._lock:
            fresh = await anyio.to_thread.run_sync(self._load_sync)
            replaced = False
            for idx, raw in enumerate(fresh):
                cand = QualityTicket.model_validate(raw)
                if cand.id.lower() == norm or cand.number.lower() == norm:
                    if cand.status == "resolved" and cand.ruling_document_id:
                        raise TicketAlreadyResolved(cand.number)
                    fresh[idx] = row
                    replaced = True
                    break
            if not replaced:
                fresh.append(row)
            await anyio.to_thread.run_sync(self._save_sync, fresh)
        return updated

    async def list_resolved(self) -> list[QualityTicket]:
        rows = await anyio.to_thread.run_sync(self._load_sync)
        return [
            ticket
            for raw in rows
            if (ticket := QualityTicket.model_validate(raw)).status == "resolved"
        ]


def _pg_store_for(log_store: object | None) -> PgQualityTicketStore | None:
    if log_store is None:
        return None
    from ocrrag_session_pg import PgSessionLog

    if isinstance(log_store, PgSessionLog):
        from .quality_tickets_pg import PgQualityTicketStore

        return PgQualityTicketStore(log_store)
    return None


class QualityTicketService:
    """Ticket store (JSON or Postgres) + outbox/SMTP notifier + live KB ruling publisher."""

    def __init__(
        self,
        root: str | Path,
        *,
        kb_dir: str | Path | None = None,
        email_to: str | None = None,
        log: object | None = None,
    ) -> None:
        self._root = Path(root)
        self._outbox_dir = self._root / "outbox"
        env_kb = os.environ.get("OCRAG_QUALITY_KB_DIR", "").strip()
        if kb_dir is not None:
            self._kb_dir = Path(kb_dir)
        elif env_kb:
            self._kb_dir = Path(env_kb)
        else:
            self._kb_dir = self._root / "kb_rulings"
        self._email_to = (
            email_to
            or os.environ.get("OCRAG_QUALITY_EMAIL_TO")
            or os.environ.get("OCRAG_QUALITY_EMAIL")
            or DEFAULT_QUALITY_EMAIL_TO
        )
        self._store: _JsonTicketStore | PgQualityTicketStore = _pg_store_for(
            log
        ) or _JsonTicketStore(self._root)
        # One publish per ticket at a time. The store's own check-then-commit leaves a window
        # in which two specialists both pass the check and both ingest a ruling; the loser's
        # 409 then arrived after its document was already in the corpus. Serializing here
        # closes it for a single API process; several nodes still need a row lock in the store.
        self._resolve_locks: dict[str, anyio.Lock] = {}
        self._create_lock = anyio.Lock()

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
        try:
            msg = EmailMessage()
            msg["Subject"] = _single_line(ticket.email_subject)
            msg["From"] = os.environ.get("OCRAG_QUALITY_EMAIL_FROM", DEFAULT_QUALITY_EMAIL_FROM)
            msg["To"] = ticket.email_to
            msg.set_content(ticket.email_body)
            with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as client:
                smtp_user = os.environ.get("OCRAG_QUALITY_SMTP_USER", "")
                smtp_pass = os.environ.get("OCRAG_QUALITY_SMTP_PASSWORD", "")
                # The letter carries the employee's question and the dialogue: encrypt it
                # whenever the server offers TLS, not only when we log in.
                client.ehlo()
                if client.has_extn("starttls"):
                    client.starttls()
                    client.ehlo()
                elif smtp_user and smtp_pass:
                    raise smtplib.SMTPNotSupportedError("server refuses STARTTLS before login")
                if smtp_user and smtp_pass:
                    client.login(smtp_user, smtp_pass)
                client.send_message(msg)
            return "smtp"
        except (OSError, ValueError) as exc:
            # The letter is already in the outbox; a header the mail library refuses must
            # not turn the employee's escalation into a 500.
            log.warning("quality_tickets: SMTP delivery failed, kept in outbox: %s", exc)
            return "outbox"

    async def find_open_duplicate(self, subject: str, question: str) -> QualityTicket | None:
        """This employee's open ticket that already asks the same question, or `None`.

        The same unanswered question asked again (a retry after a timeout, the employee
        asking twice) is one piece of work for the Service: a second number and a second
        letter only split the answer across two tickets. Only the caller's own tickets are
        matched: the returned ticket carries its dialogue, which is not another employee's
        to read.
        """
        key = _question_key(question)
        if not key:
            return None
        page = await self._store.list_tickets(status="open", limit=200)
        for ticket in page.items:
            if ticket.created_by == subject and _question_key(ticket.question) == key:
                return ticket
        return None

    async def create(self, principal: Principal, data: QualityTicketCreateRequest) -> QualityTicket:
        principal.require("ask")
        async with self._create_lock:
            existing = await self.find_open_duplicate(principal.subject, data.question)
            if existing is not None:
                return existing
            return await self._create_new(principal, data)

    async def _create_new(
        self, principal: Principal, data: QualityTicketCreateRequest
    ) -> QualityTicket:
        now_iso = datetime.now(UTC).isoformat()
        topic = _single_line(data.topic) or _single_line(data.question)[:100]

        def build(seq: int) -> QualityTicket:
            ticket_id = f"sk-{seq:04d}"
            number = f"СК-{seq:04d}"
            subject = f"[Служба качества №{number}] {topic}"
            body = format_email_body(
                number=number,
                topic=topic,
                question=data.question,
                assistant_note=data.assistant_note,
                session_id=data.session_id,
                dialogue=data.dialogue,
                created_by=principal.subject,
                created_at=now_iso,
            )
            return QualityTicket(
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

        async def deliver(ticket: QualityTicket) -> EmailDelivery:
            return await anyio.to_thread.run_sync(self._deliver_email_sync, ticket)

        return await self._store.create_ticket(build, deliver)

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
        return await self._store.list_tickets(status=status, limit=limit)

    async def get_ticket(self, principal: Principal, ticket_id: str) -> QualityTicket:
        if not principal.allows("feedback:read"):
            principal.require("ask")
        ticket = await self._store.get_ticket(ticket_id)
        if principal.allows("feedback:read") or ticket.created_by == principal.subject:
            return ticket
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
        key = ticket_id.strip().lower()
        lock = self._resolve_locks.setdefault(key, anyio.Lock())
        async with lock:
            return await self._resolve_locked(principal, service, ticket_id, data)

    async def _resolve_locked(
        self,
        principal: Principal,
        service: PipelineService,
        ticket_id: str,
        data: QualityTicketResolveRequest,
    ) -> QualityTicket:
        reg_title = data.regulation_title.strip()
        reg_id = data.regulation_document_id.strip()
        if reg_id and not reg_title:
            try:
                reg_title = await service.document_label(principal, reg_id)
            except Exception:
                reg_title = ""

        current = await self._store.check_open_for_resolve(ticket_id)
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
        md_text = format_ruling_markdown(updated)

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
        meta_attrs: dict[str, str] = {
            "kind": "quality_ruling",
            "ticket_number": _shorten_tag(updated.number),
        }
        if reg_id:
            meta_attrs["linked_document_id"] = _shorten_tag(reg_id)
        if reg_title:
            meta_attrs["linked_regulation"] = _shorten_tag(reg_title)

        staged = await service.stage_upload(
            principal, name=ruling_name, data=md_text.encode("utf-8")
        )
        # Rulings are corporate-wide knowledge base entries: mark them public (`owner=*`
        # under multi-tenancy) at ingest time so every employee can retrieve them.
        report = await service.ingest_upload(
            principal,
            staged.upload_id,
            title=ruling_title[:200],
            name=ruling_name,
            attrs=meta_attrs,
            public=True,
        )
        if report.document_id:
            updated = updated.model_copy(update={"ruling_document_id": report.document_id})

        return await self._store.commit_resolved(updated)

    async def export_sft_jsonl(self, principal: Principal) -> str:
        principal.require("feedback:read")
        resolved = await self._store.list_resolved()
        lines: list[str] = []
        for ticket in resolved:
            if not ticket.specialist_answer.strip():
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


def original_question(history: Sequence[Turn], query: str) -> str:
    """The employee's question that opened the current clarification chain.

    The chain runs back from the current turn to the last grounded answer (an assistant
    turn with citations). Its first user turn is the question; later user turns are replies
    to clarifying questions («Технические дирекции», «Затрудняюсь ответить»).
    """
    first = " ".join(query.split())
    asked_back = False
    for turn in reversed(history):
        if turn.role == "assistant":
            if turn.citations:
                break
            asked_back = True
        elif turn.text.strip() and asked_back:
            # Only a message the assistant answered with a clarifying question opens the
            # chain; an earlier unanswered message is not the question being escalated.
            first = " ".join(turn.text.split())
            asked_back = False
    return first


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

    question = original_question(history, query)
    turns = list(history)
    if question != " ".join(query.split()):
        # After clarifications the current reply is «Затрудняюсь ответить»: the Service needs
        # the question that was asked, and the reply belongs with the rest of the dialogue.
        turns.append(Turn(role="user", text=query))
    dialogue = tuple(TicketTurnView(role=t.role, text=t.text) for t in turns[-6:])
    topic = answer.attrs.get("missing_topic", "").strip() or question[:100]
    try:
        ticket = await tickets.create(
            principal,
            QualityTicketCreateRequest(
                question=question[:4000],
                topic=topic[:200],
                assistant_note=answer.text[:4000],
                session_id=session_id,
                dialogue=dialogue,
            ),
        )
    except Exception as exc:
        # The answer is already decided: «обратитесь в Службу качества» must reach the
        # employee even when the ticket store or the mail relay is down. The turn records
        # that the hand-off is pending instead of failing as a whole.
        log.exception("quality_tickets: escalation ticket was not created")
        return answer.model_copy(
            update={"attrs": {**answer.attrs, "ticket_error": type(exc).__name__}}
        )
    enriched_attrs = {
        **answer.attrs,
        "ticket_id": ticket.id,
        "ticket_number": ticket.number,
        "ticket_email_to": ticket.email_to,
        "ticket_email_subject": ticket.email_subject,
    }
    return answer.model_copy(update={"attrs": enriched_attrs})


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
    "TicketAlreadyResolved",
    "TicketStatus",
    "TicketTurnView",
    "maybe_escalate_ticket",
]
