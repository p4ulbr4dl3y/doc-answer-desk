"""Opt-in answer feedback and reviewer-only listing."""

from __future__ import annotations

from typing import Annotated

from litestar import get, put
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.params import FromPath, JSONBody, Parameter
from ocrrag_services import (
    SESSION_ID_PATTERN,
    FeedbackPage,
    FeedbackRecord,
    FeedbackRequest,
    Principal,
)
from pydantic import BaseModel

from ..openapi import SESSION_ERRORS

_SessionId = Annotated[str, FromPath[str], Parameter(pattern=SESSION_ID_PATTERN)]
_AnswerSeq = Annotated[int, FromPath[int], Parameter(ge=1, le=2_147_483_647)]


class FeedbackAvailability(BaseModel):
    available: bool


@get("/feedback/availability", responses=SESSION_ERRORS)
async def feedback_availability(
    principal: NamedDependency[Principal], state: State
) -> FeedbackAvailability:
    principal.require("ask")
    return FeedbackAvailability(available=state.chat.feedback_available())


@put("/feedback/{session_id:str}/{answer_seq:int}", status_code=200, responses=SESSION_ERRORS)
async def put_feedback(
    session_id: _SessionId,
    answer_seq: _AnswerSeq,
    data: JSONBody[FeedbackRequest],
    principal: NamedDependency[Principal],
    state: State,
) -> FeedbackRecord:
    return await state.chat.submit_feedback(principal, session_id, answer_seq, data)


@get("/feedback", responses=SESSION_ERRORS)
async def list_feedback(
    principal: NamedDependency[Principal],
    state: State,
    limit: Annotated[int, Parameter(ge=1, le=100)] = 50,
    before: Annotated[int | None, Parameter(ge=1, le=9_223_372_036_854_775_807)] = None,
) -> FeedbackPage:
    return await state.chat.list_feedback(principal, limit=limit, before=before)
