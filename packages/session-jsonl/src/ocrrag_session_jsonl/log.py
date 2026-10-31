"""One append-only JSONL file per session.

The log is an event journal, not a database: one writer per session, `O_APPEND` plus
`flock`, and no in-place edits. A reader tolerates a last line that is not valid JSON (a
crash during append) but refuses everything else that does not match the schema, wherever
it sits. Session ids are validated, so a caller cannot escape the root directory.

Schema evolution: every line carries `v`. A breaking change bumps `v` and keeps a reader
for the old version; new optional fields are still rejected by `Spec` on old readers,
which is deliberate - a log that silently drops fields is worse than an explicit error.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Final, Literal

import anyio
from ocrrag_core import Citation, OcrRagError, Spec, Turn
from pydantic import Field, TypeAdapter, ValidationError

# A session id is minted by whoever starts the dialogue, so the rule is a wire contract,
# not a filesystem detail: a browser must be able to generate one that the server accepts.
SESSION_ID_PATTERN: Final[str] = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$"
_SESSION_ID_RE = re.compile(SESSION_ID_PATTERN)


class SessionError(OcrRagError):
    """Base for session log failures."""


class SessionNotFound(SessionError):
    pass


class SessionExists(SessionError):
    pass


class SessionCorrupt(SessionError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat()


class EventBase(Spec):
    v: int = 1
    seq: int = 0
    ts: str = Field(default_factory=_now)


class SessionStarted(EventBase):
    type: Literal["session"] = "session"
    session_id: str
    namespace: str
    pipeline_hash: str
    model: str = ""
    title: str = ""
    attrs: dict[str, str] = Field(default_factory=dict)


class UserMessage(EventBase):
    type: Literal["user"] = "user"
    text: str


class ToolCallEvent(EventBase):
    type: Literal["tool_call"] = "tool_call"
    call_id: str
    name: str
    arguments: str = "{}"


class HitRef(Spec):
    chunk_id: str
    document_id: str = ""
    score: float = 0.0


class ToolResultEvent(EventBase):
    type: Literal["tool_result"] = "tool_result"
    call_id: str
    hits: tuple[HitRef, ...] = ()


class AssistantMessage(EventBase):
    type: Literal["assistant"] = "assistant"
    text: str
    citations: tuple[Citation, ...] = ()
    attrs: dict[str, str] = Field(default_factory=dict)


Event = Annotated[
    SessionStarted | UserMessage | ToolCallEvent | ToolResultEvent | AssistantMessage,
    Field(discriminator="type"),
]
_EVENTS = TypeAdapter(Event)
TAIL_BYTES = 64 * 1024


def _truncate_partial_tail(fd: int) -> None:
    """Drop an unfinished last line left by a crash, so the next append starts clean."""
    end = os.lseek(fd, 0, os.SEEK_END)
    if end == 0:
        return
    os.lseek(fd, end - 1, os.SEEK_SET)
    if os.read(fd, 1) == b"\n":
        return
    start = max(0, end - TAIL_BYTES)
    os.lseek(fd, start, os.SEEK_SET)
    cut = os.read(fd, end - start).rfind(b"\n")
    if cut < 0:
        raise SessionCorrupt("session file has no complete line")
    os.ftruncate(fd, start + cut + 1)


def _last_seq(fd: int) -> int:
    """Highest `seq` in an open file, reading only its tail. A partial line is skipped."""
    end = os.lseek(fd, 0, os.SEEK_END)
    if end == 0:
        return 0
    start = max(0, end - TAIL_BYTES)
    os.lseek(fd, start, os.SEEK_SET)
    seq = _seq_in_chunk(os.read(fd, end - start))
    if seq is None and start > 0:
        # A single event larger than the window: the tail starts mid-line, read it all.
        os.lseek(fd, 0, os.SEEK_SET)
        seq = _seq_in_chunk(os.read(fd, end))
    return 0 if seq is None else seq


def _seq_in_chunk(raw: bytes) -> int | None:
    for line in reversed(raw.decode("utf-8", errors="replace").splitlines()):
        if not line.strip():
            continue
        try:
            return _EVENTS.validate_json(line).seq
        except ValidationError:
            continue
    return None


class SessionLog:
    """Filesystem-backed session journal: `<root>/<session_id>.jsonl`."""

    def __init__(self, root: str | Path = "data/sessions") -> None:
        self.root = Path(root)

    # --- paths -------------------------------------------------------------

    def path(self, session_id: str) -> Path:
        if not _SESSION_ID_RE.match(session_id):
            raise SessionError(f"invalid session id {session_id!r}")
        return self.root / f"{session_id}.jsonl"

    # --- write -------------------------------------------------------------

    async def start(
        self,
        session_id: str,
        *,
        namespace: str,
        pipeline_hash: str,
        model: str = "",
        title: str = "",
        attrs: dict[str, str] | None = None,
    ) -> SessionStarted:
        """Open a journal. `attrs` carries application metadata such as the owner subject.

        The header is the only place a new field may land without a schema version bump:
        `attrs` already exists in `SessionStarted`, so old readers and old files agree.
        """
        event = SessionStarted(
            session_id=session_id,
            namespace=namespace,
            pipeline_hash=pipeline_hash,
            model=model,
            title=title,
            attrs=dict(attrs or {}),
        )
        path = self.path(session_id)
        await anyio.to_thread.run_sync(self._start_sync, path, event.model_dump_json() + "\n")
        return event

    async def append(self, session_id: str, event: Event) -> Event:
        """Append `event` with the next `seq`. The caller's `seq` is ignored.

        `seq` is assigned under the file lock, so replay never depends on wall-clock time
        and two writers in the same process cannot duplicate a number.
        """
        path = self.path(session_id)
        return await anyio.to_thread.run_sync(self._append_sync, path, event)

    # --- read --------------------------------------------------------------

    async def read(self, session_id: str) -> list[Event]:
        return await anyio.to_thread.run_sync(self._read_sync, self.path(session_id))

    async def history(self, session_id: str, *, limit: int = 10) -> tuple[Turn, ...]:
        """Last `limit` user/assistant turns, ready for `AnswerOptions.history`.

        Assistant turns keep their citations, so an agent can resolve a `[chunk_id]`
        from an earlier answer even when the chunk is not in the current hits.
        """
        events = await self.read(session_id)
        turns: list[Turn] = []
        for event in events:
            if isinstance(event, UserMessage):
                turns.append(Turn(role="user", text=event.text))
            elif isinstance(event, AssistantMessage):
                turns.append(Turn(role="assistant", text=event.text, citations=event.citations))
        if limit <= 0:
            return ()
        return tuple(turns[-limit:])

    async def list_sessions(self) -> list[SessionStarted]:
        return await anyio.to_thread.run_sync(self._list_sync)

    # --- sync internals (thread offload) -----------------------------------

    def _start_sync(self, path: Path, line: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise SessionExists(f"session already exists: {path.name}") from exc
        try:
            os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)

    def _append_sync(self, path: Path, event: Event) -> Event:
        try:
            fd = os.open(path, os.O_RDWR | os.O_APPEND)
        except FileNotFoundError as exc:
            raise SessionNotFound(f"session not found: {path.name}") from exc
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            _truncate_partial_tail(fd)
            stored = event.model_copy(update={"seq": _last_seq(fd) + 1})
            os.write(fd, (stored.model_dump_json() + "\n").encode("utf-8"))
            os.fsync(fd)
            return stored
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def _read_sync(self, path: Path) -> list[Event]:
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            raise SessionNotFound(f"session not found: {path.name}") from exc

        lines = text.splitlines()
        events: list[Event] = []
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                json.loads(line)
            except ValueError as exc:
                if index == len(lines) - 1:
                    # A crash during append leaves one partial line; drop it.
                    break
                raise SessionCorrupt(f"{path.name}:{index + 1}: {exc}") from exc
            try:
                events.append(_EVENTS.validate_json(line))
            except ValidationError as exc:
                # Valid JSON but wrong schema: never drop it silently, a newer writer
                # would otherwise lose events on an older reader.
                raise SessionCorrupt(f"{path.name}:{index + 1}: {exc}") from exc
        return events

    def _list_sync(self) -> list[SessionStarted]:
        if not self.root.exists():
            return []
        sessions: list[SessionStarted] = []
        for path in self.root.glob("*.jsonl"):
            try:
                with path.open(encoding="utf-8") as handle:
                    line = handle.readline()
                event = _EVENTS.validate_json(line)
            except (OSError, ValidationError):
                continue
            if isinstance(event, SessionStarted):
                sessions.append(event)
        return sorted(sessions, key=lambda event: event.ts, reverse=True)


__all__ = [
    "AssistantMessage",
    "Event",
    "HitRef",
    "SessionCorrupt",
    "SessionError",
    "SessionExists",
    "SessionLog",
    "SessionNotFound",
    "SessionStarted",
    "ToolCallEvent",
    "ToolResultEvent",
    "UserMessage",
]
