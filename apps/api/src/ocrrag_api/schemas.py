"""Request and response bodies. Frozen and closed: the wire shape is a contract."""

from __future__ import annotations

from ocrrag_core import Answer
from ocrrag_services import SessionInfo
from pydantic import BaseModel, ConfigDict, Field


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AskRequest(ApiModel):
    query: str = Field(min_length=1)
    session: str | None = None
    document_ids: tuple[str, ...] = ()


class AskResponse(ApiModel):
    namespace: str
    answer: Answer
    session: str | None = None


class IngestAccepted(ApiModel):
    job_id: str
    state: str


class JobStatus(ApiModel):
    job_id: str
    state: str
    total: int | None
    processed: int
    error: str | None = None


class SessionsResponse(ApiModel):
    sessions: tuple[SessionInfo, ...]


__all__ = [
    "AskRequest",
    "AskResponse",
    "IngestAccepted",
    "JobStatus",
    "SessionsResponse",
]
