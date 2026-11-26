"""Shared data models, constants, and errors for Quality Service tickets."""

from __future__ import annotations

from pathlib import Path
from typing import Final, Literal

from pydantic import Field

from .models import ServiceModel
from .policy import MAX_REGULATION_REF_CHARS, MAX_SECTION_REF_CHARS, MAX_SPECIALIST_ANSWER_CHARS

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


class TicketAlreadyResolved(Exception):
    """The ticket already published a ruling; a second one would answer the same question twice."""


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
    specialist_answer: str = Field(min_length=3, max_length=MAX_SPECIALIST_ANSWER_CHARS)
    regulation_document_id: str = Field(default="", max_length=120)
    regulation_title: str = Field(default="", max_length=MAX_REGULATION_REF_CHARS)
    section_ref: str = Field(default="", max_length=MAX_SECTION_REF_CHARS)


def sequence_of(ticket_id: str) -> int:
    """The number a stored ticket carries, read back from its own id (`sk-0004` → `4`)."""
    tail = ticket_id.rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else 0


__all__ = [
    "DEFAULT_QUALITY_EMAIL_FROM",
    "DEFAULT_QUALITY_EMAIL_TO",
    "DEFAULT_QUALITY_KB_ROOT",
    "SFT_SYSTEM_PROMPT",
    "EmailDelivery",
    "QualityTicket",
    "QualityTicketCreateRequest",
    "QualityTicketNotFound",
    "QualityTicketPage",
    "QualityTicketResolveRequest",
    "TicketAlreadyResolved",
    "TicketStatus",
    "TicketTurnView",
    "sequence_of",
]
