"""HTTP routes for Quality Service (`Служба качества`) tickets, live KB replenish & SFT export."""

from __future__ import annotations

from typing import Annotated

from litestar import Response, get, post
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.exceptions import NotFoundException
from litestar.params import FromPath, JSONBody, Parameter
from ocrrag_core import StoreUnavailable
from ocrrag_services import (
    Principal,
    QualityTicket,
    QualityTicketCreateRequest,
    QualityTicketNotFound,
    QualityTicketPage,
    QualityTicketResolveRequest,
    QualityTicketService,
    TicketStatus,
    TicketTurnView,
)

from ..openapi import INGEST_ERRORS, SESSION_ERRORS


def _tickets(state: State) -> QualityTicketService:
    svc: QualityTicketService | None = getattr(state.chat, "quality_tickets", None)
    if svc is None:
        raise StoreUnavailable("quality tickets store is not initialized")
    return svc


@get("/quality-tickets", responses=SESSION_ERRORS)
async def list_quality_tickets(
    principal: NamedDependency[Principal],
    state: State,
    status: Annotated[TicketStatus | None, Parameter()] = None,
    limit: Annotated[int, Parameter(ge=1, le=200)] = 50,
) -> QualityTicketPage:
    principal.require("feedback:read")
    return await _tickets(state).list_tickets(principal, status=status, limit=limit)


@post("/quality-tickets", status_code=201, responses=SESSION_ERRORS)
async def create_quality_ticket(
    data: JSONBody[QualityTicketCreateRequest],
    principal: NamedDependency[Principal],
    state: State,
) -> QualityTicket:
    principal.require("ask")
    return await _tickets(state).create(principal, data)


@get("/quality-tickets/export-sft", responses=SESSION_ERRORS)
async def export_quality_tickets_sft(
    principal: NamedDependency[Principal],
    state: State,
) -> Response[str]:
    principal.require("feedback:read")
    jsonl = await _tickets(state).export_sft_jsonl(principal)
    return Response(
        content=jsonl,
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": 'attachment; filename="quality-service-sft.jsonl"',
        },
    )


@get("/quality-tickets/{ticket_id:str}", responses=SESSION_ERRORS)
async def get_quality_ticket(
    ticket_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=64)],
    principal: NamedDependency[Principal],
    state: State,
) -> QualityTicket:
    try:
        return await _tickets(state).get_ticket(principal, ticket_id)
    except QualityTicketNotFound as exc:
        raise NotFoundException(detail=f"quality ticket not found: {exc}") from exc


@get("/quality-tickets/{ticket_id:str}/dialogue", responses=SESSION_ERRORS)
async def get_quality_ticket_dialogue(
    ticket_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=64)],
    principal: NamedDependency[Principal],
    state: State,
) -> tuple[TicketTurnView, ...]:
    """The dialogue behind a ticket, read-only: the specialist reads it, never writes into it."""
    try:
        return await _tickets(state).dialogue(principal, ticket_id)
    except QualityTicketNotFound as exc:
        raise NotFoundException(detail=f"quality ticket not found: {exc}") from exc


@post("/quality-tickets/{ticket_id:str}/resolve", status_code=200, responses=INGEST_ERRORS)
async def resolve_quality_ticket(
    ticket_id: Annotated[str, FromPath[str], Parameter(min_length=1, max_length=64)],
    data: JSONBody[QualityTicketResolveRequest],
    principal: NamedDependency[Principal],
    state: State,
) -> QualityTicket:
    principal.require("feedback:read")
    principal.require("ingest")
    try:
        return await _tickets(state).resolve(principal, state.service, ticket_id, data)
    except QualityTicketNotFound as exc:
        raise NotFoundException(detail=f"quality ticket not found: {exc}") from exc
