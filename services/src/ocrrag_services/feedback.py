"""Extract an owner-authorized turn for a prospective feedback submission.

This is a read-only projection, not a feedback store or an authorization to retain a copy.
A storage implementation must coordinate its write with session deletion; taking this
snapshot and saving it later in a separate store cannot provide that guarantee.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from ocrrag_core import Citation, ConfigError
from ocrrag_session_jsonl import (
    AssistantMessage,
    Event,
    SessionCorrupt,
    SessionStarted,
    SessionStore,
    UserMessage,
)
from pydantic import Field, field_validator, model_validator

from .journal import check_session_owner
from .models import ServiceModel
from .policy import MAX_FEEDBACK_COMMENT_CHARS
from .principal import Principal
from .session_views import to_message


class FeedbackContext(ServiceModel):
    """Only the explicitly selected question, answer and citations, not the dialogue."""

    session_id: str
    question_seq: int
    answer_seq: int
    question: str
    answer: str
    citations: tuple[Citation, ...]
    refused: bool | None
    # Legacy: a stored context written before the flag was dropped still carries this key,
    # and a row that cannot be read is a lost report. Never written now.
    truncated: bool = False
    escalation_outcome: Literal["answered", "refused", "failed"] | None = None


class FeedbackRequest(ServiceModel):
    """One explicit submission; no context is trusted from the caller."""

    session_started_at: str = Field(min_length=1, max_length=64)
    rating: Literal["helpful", "problem"]
    reason: Literal["answer", "source", "search", "ocr", "refusal", "other"] | None = None
    comment: str = Field(default="", max_length=MAX_FEEDBACK_COMMENT_CHARS)
    consent: Literal[True]

    @field_validator("consent", mode="before")
    @classmethod
    def explicit_consent(cls, value: object) -> object:
        if value is not True:
            raise ValueError("explicit consent is required")
        return value

    @model_validator(mode="after")
    def reason_matches_rating(self) -> FeedbackRequest:
        if self.rating == "helpful" and self.reason is not None:
            raise ValueError("a helpful rating must not have a problem reason")
        if self.rating == "problem" and self.reason is None:
            raise ValueError("a problem rating needs a reason")
        return self


class FeedbackRecord(ServiceModel):
    id: int
    context: FeedbackContext
    rating: Literal["helpful", "problem"]
    reason: Literal["answer", "source", "search", "ocr", "refusal", "other"] | None
    comment: str
    updated_at: str


class FeedbackPage(ServiceModel):
    items: tuple[FeedbackRecord, ...]
    next_before: int | None = None


async def feedback_context(
    principal: Principal, log: SessionStore, session_id: str, answer_seq: int
) -> FeedbackContext:
    """Resolve an answer from the owner's journal; never infer a question by position.

    This operation does not itself authorize a reviewer or persist anything. Unknown,
    legacy and failed answers are rejected rather than paired with a guessed question.
    """
    principal.require("ask")
    events = await log.read(session_id)
    return context_from_events(principal, events, session_id, answer_seq)


def context_from_events(
    principal: Principal, events: Sequence[Event], session_id: str, answer_seq: int
) -> FeedbackContext:
    """Apply the same policy to events read inside a storage transaction."""
    principal.require("ask")
    if not events or not isinstance(events[0], SessionStarted):
        raise SessionCorrupt(f"{session_id}: journal does not start with a session event")
    check_session_owner(principal, session_id, events[0])
    answer = next(
        (
            event
            for event in events
            if isinstance(event, AssistantMessage) and event.seq == answer_seq
        ),
        None,
    )
    if answer is None or "error" in answer.attrs:
        raise ConfigError("feedback requires a completed recorded answer")
    question_seq = to_message(answer).question_seq
    question = next(
        (event for event in events if isinstance(event, UserMessage) and event.seq == question_seq),
        None,
    )
    if question is None:
        raise ConfigError("the answer has no verifiable question reference")
    return FeedbackContext(
        session_id=session_id,
        question_seq=question.seq,
        answer_seq=answer.seq,
        question=question.text,
        answer=answer.text,
        citations=answer.citations,
        refused=answer.refused,
        escalation_outcome=answer.escalation.outcome if answer.escalation else None,
    )
