"""The question and its turn: the two bodies the ask routes take and return.

They live apart from `schemas.py` for the reason `search_schemas.py` does: a body whose
shape is still moving — a turn stopped by a queued job, an answer that arrives from the
journal — keeps its own file, so the shared schemas keep one reason to change.
"""

from __future__ import annotations

from typing import Literal

from ocrrag_core import Answer
from ocrrag_services import (
    MAX_FILTER_DOCUMENTS,
    MAX_QUERY_CHARS,
    MAX_SEARCH_CANDIDATES,
    MAX_SEARCH_K,
    MIN_SEARCH_K,
    SESSION_ID_PATTERN,
)
from pydantic import Field, field_validator

from .schemas import ApiModel, SessionId, _no_blank_items


class AskRequest(ApiModel):
    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    # The caller mints the id, so the rule is published here rather than discovered from a
    # 500 when a bad id reaches the journal. Litestar drops `pattern` from an optional
    # union in OpenAPI, so the rule travels in the description as well: a generated client
    # must know it without reading the journal.
    session: SessionId | None = Field(
        default=None,
        description=(f"dialogue to continue; mint it yourself, it must match {SESSION_ID_PATTERN}"),
    )
    document_ids: tuple[str, ...] = Field(default=(), max_length=MAX_FILTER_DOCUMENTS)
    # Same knobs as `SearchRequest`; `None` keeps the pipeline's configured window, so an
    # existing caller sees no change (ADR-0027).
    k: int | None = Field(default=None, ge=MIN_SEARCH_K, le=MAX_SEARCH_K)
    candidates: int | None = Field(default=None, ge=MIN_SEARCH_K, le=MAX_SEARCH_CANDIDATES)
    max_per_document: int | None = Field(default=None, ge=1, le=MAX_SEARCH_K)
    # On-demand deep search: `auto` lets the configured second answerer run, and only if
    # the first one refused. Off by default, because it costs a second model loop on
    # questions that were correctly refused.
    escalation: Literal["off", "auto"] = Field(
        default="off",
        description="auto runs the pipeline's deep answerer when the first answer refused",
    )

    @field_validator("document_ids")
    @classmethod
    def _document_ids_are_not_blank(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _no_blank_items(values)


class AskResponse(ApiModel):
    namespace: str
    answer: Answer
    session: str | None = None
    question_seq: int = 0
    message_seq: int = 0


class TurnStopRequest(ApiModel):
    """Which dialogue's turn to stop; the answer is not needed to identify it."""

    session: SessionId


class TurnStopResponse(ApiModel):
    """Whether anything was actually stopped: stopping nothing is not a failure."""

    cancelled: bool


__all__ = ["AskRequest", "AskResponse", "TurnStopRequest", "TurnStopResponse"]
