"""The two texts a ticket produces: the letter to the Service, and the ruling it publishes.

Both are prose written for a person and both are stored verbatim — the letter in the
`0600` outbox, the ruling as a Markdown document in the corpus — so they live together and
apart from the store: a wording change is a change to what people read, not to how a ticket
is numbered or saved.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # The models live with the store (`quality_tickets`), which imports this module to
    # render what it saves. The annotation-only import is what keeps the two files from
    # importing each other at run time; `from __future__ import annotations` makes it free.
    from .quality_tickets import QualityTicket, TicketTurnView


def format_email_body(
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


def format_ruling_markdown(ticket: QualityTicket) -> str:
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
