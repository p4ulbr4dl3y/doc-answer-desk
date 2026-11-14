"""What a chat use case needs from a session journal, independent of JSONL on disk."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Protocol, runtime_checkable

from ocrrag_core import Turn

from .log import Event, SessionStarted


@runtime_checkable
class SessionStore(Protocol):
    """Append-only dialogue storage; `SessionLog` is the filesystem adapter (ADR-0057)."""

    async def start(
        self,
        session_id: str,
        *,
        namespace: str,
        pipeline_hash: str,
        model: str = "",
        title: str = "",
        attrs: dict[str, str] | None = None,
    ) -> SessionStarted: ...

    async def append(self, session_id: str, event: Event) -> Event: ...

    async def append_unless(
        self, session_id: str, event: Event, taken: Callable[[Sequence[Event]], bool]
    ) -> Event | None:
        """Append `event` unless `taken(events so far)`; `None` when it was not written.

        The read and the write are one step with respect to every other append to the
        same dialogue, on every node that shares the store. A caller that reads, decides
        and appends on its own has a gap between the three, and two of them fill it.
        """
        ...

    async def read(self, session_id: str) -> list[Event]: ...

    async def history(self, session_id: str, *, limit: int = 10) -> tuple[Turn, ...]: ...

    async def list_sessions(self) -> list[SessionStarted]: ...

    async def delete(self, session_id: str) -> None: ...
