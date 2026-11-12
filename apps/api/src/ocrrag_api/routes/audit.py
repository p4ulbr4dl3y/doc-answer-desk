"""The operations journal over HTTP: what this deployment did, newest first (F-13).

`GET /audit` serves the same journal the middleware writes for every journaled
operation; `GET /keys/audit` keeps its own shape for the clients that read key events.
Both need `keys:admin`: the journal names who did what, which is itself sensitive.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from litestar import get
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.params import Parameter
from ocrrag_services import Principal
from ocrrag_services.audit import AuditEntry
from ocrrag_services.keys import ADMIN_SCOPE
from pydantic import BaseModel, ConfigDict, Field

from ..openapi import KEY_ERRORS


class OperationAuditEventResponse(BaseModel):
    """One journaled operation: identifiers and volumes, never document content."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: str = Field(min_length=1, max_length=64)
    at: datetime
    subject: str
    key_id: str | None = None
    scope: str
    action: str
    resource: str = ""
    result: str = "ok"
    bytes: int = 0
    status: int = 200


class OperationsAuditResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    events: tuple[OperationAuditEventResponse, ...]


def _view(event: AuditEntry) -> OperationAuditEventResponse:
    return OperationAuditEventResponse(
        request_id=event.request_id,
        at=event.at,
        subject=event.subject,
        key_id=event.key_id,
        scope=event.scope,
        action=event.action,
        resource=event.resource,
        result=event.result,
        bytes=event.bytes,
        status=event.status,
    )


@get("/audit", responses=KEY_ERRORS)
async def read_audit(
    state: State,
    principal: NamedDependency[Principal],
    limit: Annotated[int, Parameter(ge=1, le=200)] = 50,
    action: Annotated[str | None, Parameter(max_length=64)] = None,
    request_id: Annotated[str | None, Parameter(max_length=64)] = None,
) -> OperationsAuditResponse:
    """The operations journal, newest first: one row per journaled operation.

    `action` and `request_id` narrow the tail (`ingest`, `search`, `ask`, … or one
    `X-Request-Id`); the key audit keeps its own route and shape at `GET /keys/audit`.
    """
    principal.require(ADMIN_SCOPE)
    events = await state.audit.list(limit, action=action, request_id=request_id)
    return OperationsAuditResponse(events=tuple(_view(event) for event in events))
