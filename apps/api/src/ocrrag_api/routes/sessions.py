"""Recorded session routes: list, read, rename and delete dialogues."""

from __future__ import annotations

from typing import Annotated

from litestar import delete, get, patch
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.params import FromPath, JSONBody, Parameter
from ocrrag_services import (
    DEFAULT_PAGE_SIZE,
    MAX_CORPUS_QUERY_CHARS,
    MAX_PAGE_SIZE,
    SESSION_ID_PATTERN,
    Principal,
    SessionInfo,
    present_message,
)

from ..openapi import SESSION_ERRORS
from ..schemas import RenameRequest, SessionDetailResponse, SessionsResponse

_SessionId = Annotated[str, FromPath[str], Parameter(pattern=SESSION_ID_PATTERN)]


@get("/sessions", responses=SESSION_ERRORS)
async def list_recorded_sessions(
    principal: NamedDependency[Principal],
    state: State,
    limit: Annotated[int, Parameter(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    before: Annotated[str | None, Parameter(max_length=128)] = None,
    q: Annotated[str | None, Parameter(max_length=MAX_CORPUS_QUERY_CHARS)] = None,
) -> SessionsResponse:
    """Sessions this caller may see, newest first, one page at a time.

    `q` filters by the name the list prints, on the server and before the cursor: a history
    search that only looked at the page the client happened to load would report «не
    найдено» about dialogues it never looked at.
    """
    page = await state.chat.list_session_page(principal, limit=limit, before=before, q=q)
    return SessionsResponse(sessions=page.sessions, next_before=page.next_before)


@get("/sessions/{session_id:str}", responses=SESSION_ERRORS)
async def recorded_session(
    session_id: _SessionId,
    principal: NamedDependency[Principal],
    state: State,
    limit: Annotated[int, Parameter(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    before: Annotated[int | None, Parameter(ge=0)] = None,
) -> SessionDetailResponse:
    """One dialogue, oldest message first; `before` walks towards the start."""
    detail = await state.chat.read_session(principal, session_id, limit=limit, before=before)
    return SessionDetailResponse(
        session=detail.session,
        messages=tuple(present_message(message) for message in detail.messages),
        next_before=detail.next_before,
        questions_before=detail.questions_before,
    )


@patch("/sessions/{session_id:str}", status_code=200, responses=SESSION_ERRORS)
async def rename_recorded_session(
    session_id: _SessionId,
    data: JSONBody[RenameRequest],
    principal: NamedDependency[Principal],
    state: State,
) -> SessionInfo:
    """Give a dialogue the name a person chose; the file keeps its original header.

    Renaming is journaled as an event, so a list screen shows the latest name and an old
    reader still parses the file it already understands.
    """
    return await state.chat.rename_session(principal, session_id, data.title)


@delete("/sessions/{session_id:str}", status_code=204, responses=SESSION_ERRORS)
async def delete_recorded_session(
    session_id: _SessionId,
    principal: NamedDependency[Principal],
    state: State,
) -> None:
    """Remove one dialogue; a foreign id is a 404, never a delete."""
    await state.chat.delete_session(principal, session_id)
