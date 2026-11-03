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
    SessionDetail,
    SessionInfo,
    delete_session,
    list_session_page,
    read_session,
    rename_session,
)

from ..schemas import RenameRequest, SessionsResponse

_SessionId = Annotated[str, FromPath[str], Parameter(pattern=SESSION_ID_PATTERN)]


@get("/sessions")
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
    page = await list_session_page(principal, state.sessions_root, limit=limit, before=before, q=q)
    return SessionsResponse(sessions=page.sessions, next_before=page.next_before)


@get("/sessions/{session_id:str}")
async def recorded_session(
    session_id: _SessionId,
    principal: NamedDependency[Principal],
    state: State,
    limit: Annotated[int, Parameter(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    before: Annotated[int | None, Parameter(ge=0)] = None,
) -> SessionDetail:
    """One dialogue, oldest message first; `before` walks towards the start."""
    return await read_session(
        principal, session_id, state.sessions_root, limit=limit, before=before
    )


@patch("/sessions/{session_id:str}", status_code=200)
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
    return await rename_session(principal, session_id, data.title, state.sessions_root)


@delete("/sessions/{session_id:str}", status_code=204)
async def delete_recorded_session(
    session_id: _SessionId,
    principal: NamedDependency[Principal],
    state: State,
) -> None:
    """Remove one dialogue; a foreign id is a 404, never a delete."""
    await delete_session(principal, session_id, state.sessions_root)
