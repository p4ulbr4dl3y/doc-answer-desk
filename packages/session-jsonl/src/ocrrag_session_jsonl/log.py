"""One append-only JSONL file per session.

The log is an event journal, not a database: one writer per session, `O_APPEND` plus
`flock`, and no in-place edits. A reader tolerates a last line that is not valid JSON (a
crash during append) but refuses everything else that does not match the schema, wherever
it sits. Session ids are validated, so a caller cannot escape the root directory.

Schema evolution: every line carries `v`, and the header says which journal format it
belongs to in `version`. A breaking change bumps `FORMAT_VERSION` and keeps a reader for
the old version; new optional fields are still rejected by `Spec` on old readers, which is
deliberate - a log that silently drops fields is worse than an explicit error.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Final, Literal, cast

import anyio
from ocrrag_core import AnswerPart, Citation, EscalationInfo, OcrRagError, Spec, Turn
from ocrrag_lib_fsutil import ensure_private_dir, open_private_fd
from pydantic import Field, TypeAdapter, ValidationError

if sys.platform == "win32":
    import msvcrt

    # Windows byte-range locks are mandatory: locking byte 0 would make every reader of the
    # journal fail. One byte far past any real journal size is the advisory stand-in.
    _LOCK_OFFSET: Final[int] = 0x7FFFFFFE

    def _lock(fd: int) -> None:
        os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
        while True:
            try:
                # LK_LOCK gives up after ~10 s of retries; a writer must wait, not fail.
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                return
            except OSError:
                continue

    def _unlock(fd: int) -> None:
        os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


# Without O_BINARY Windows opens the fd in text mode and `os.write` turns LF into CRLF.
_O_BINARY: Final[int] = getattr(os, "O_BINARY", 0)

# A session id is minted by whoever starts the dialogue, so the rule is a wire contract,
# not a filesystem detail: a browser must be able to generate one that the server accepts.
SESSION_ID_PATTERN: Final[str] = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$"
_SESSION_ID_RE = re.compile(SESSION_ID_PATTERN)

# Journal format version. A v1 file has no `version` field, so the model default stays 1
# for reading and the writer states 2 explicitly; a reader that meets a future version
# refuses the file instead of guessing which fields it may ignore.
FORMAT_VERSION: Final[int] = 2
SUPPORTED_VERSIONS: Final[frozenset[int]] = frozenset({1, FORMAT_VERSION})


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
    # Absent in v1 journals, which is why the default is 1 and only `start` writes 2.
    version: int = 1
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


class SessionRenamed(EventBase):
    """A new title. The last event wins; the header is never rewritten."""

    type: Literal["session_renamed"] = "session_renamed"
    title: str


# A row in a list of dialogues needs a name. A journal that never carried one is named
# after its first question, cut to the width a list row can hold.
FALLBACK_TITLE_CHARS: Final[int] = 60


def effective_title(events: Sequence[Event], fallback: str = "") -> str:
    """The title a reader should show: the header, unless a rename came later.

    A dialogue started without a title — an interrupted first turn, a journal written by an
    older client — still answers to something: its first question. A list that shows a row
    with a timestamp and no name is indistinguishable from a row that failed to load.
    """
    title = fallback
    for event in events:
        if isinstance(event, SessionRenamed):
            title = event.title
    if title.strip():
        return title
    return _question_title(events)


def _question_text(raw: str) -> str:
    """One question flattened to a row: whitespace collapsed and cut with an ellipsis."""
    text = " ".join(raw.split())
    if len(text) <= FALLBACK_TITLE_CHARS:
        return text
    # The ellipsis is honest: the question goes on, the row does not.
    return text[:FALLBACK_TITLE_CHARS].rstrip() + "\u2026"


def _question_title(events: Sequence[Event]) -> str:
    """The first question, flattened to one line and cut where a row ends."""
    for event in events:
        if not isinstance(event, UserMessage):
            continue
        text = _question_text(event.text)
        if text:
            return text
    return ""


class AssistantMessage(EventBase):
    type: Literal["assistant"] = "assistant"
    text: str
    citations: tuple[Citation, ...] = ()
    attrs: dict[str, str] = Field(default_factory=dict)
    # The answer laid out for a reader (ADR-0078). `text` stays the log with its chunk
    # markers; a reloaded dialogue prints `body`, and a record written before the field
    # existed reads with an empty one and falls back to `text`.
    body: tuple[AnswerPart, ...] = ()
    # The answer's own verdicts, not something a reader re-guesses from its wording.
    # Additive and optional: a journal written before these fields existed reads with the
    # same defaults `Answer` uses, so no migration is needed and the format stays v2.
    grounding: Literal["answerer", "auto"] = "answerer"
    refused: bool | None = None
    # Legacy: answerers wrote this flag before it was dropped from `Answer`. Never written
    # now; kept here so a journal recorded earlier still parses (the model is closed).
    truncated: bool = False
    # Who the deeper answerer was and how it ended. A reloaded dialogue shows the same
    # "deep search" chip a live turn did instead of silently losing it.
    escalation: EscalationInfo | None = None


Event = Annotated[
    SessionStarted
    | UserMessage
    | ToolCallEvent
    | ToolResultEvent
    | SessionRenamed
    | AssistantMessage,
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
        # `/sessions` is a list of headers, not a replay: remember each summary and
        # re-read only files whose mtime or size changed (PERF-06).
        self._summaries: dict[Path, tuple[int, int, SessionStarted]] = {}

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
            version=FORMAT_VERSION,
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
        return cast(Event, await anyio.to_thread.run_sync(self._append_sync, path, event, None))

    async def append_unless(
        self, session_id: str, event: Event, taken: Callable[[Sequence[Event]], bool]
    ) -> Event | None:
        """Append unless `taken(events so far)`, decided under the same file lock."""
        path = self.path(session_id)
        return await anyio.to_thread.run_sync(self._append_sync, path, event, taken)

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
                turns.append(
                    Turn(
                        role="assistant",
                        text=event.text,
                        citations=event.citations,
                        decision=(event.attrs or {}).get("decision", ""),
                    )
                )
        if limit <= 0:
            return ()
        return tuple(turns[-limit:])

    async def list_sessions(self) -> list[SessionStarted]:
        return await anyio.to_thread.run_sync(self._list_sync)

    async def delete(self, session_id: str) -> None:
        """Remove one journal. A missing file is a typed error, like `read`."""
        await anyio.to_thread.run_sync(self._delete_sync, self.path(session_id))

    # --- sync internals (thread offload) -----------------------------------

    def _start_sync(self, path: Path, line: str) -> None:
        ensure_private_dir(path.parent)
        try:
            fd = open_private_fd(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY)
        except FileExistsError as exc:
            raise SessionExists(f"session already exists: {path.name}") from exc
        try:
            os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        self._summaries.pop(path, None)

    def _append_sync(
        self, path: Path, event: Event, taken: Callable[[Sequence[Event]], bool] | None
    ) -> Event | None:
        try:
            fd = open_private_fd(path, os.O_RDWR | os.O_APPEND | _O_BINARY)
        except FileNotFoundError as exc:
            raise SessionNotFound(f"session not found: {path.name}") from exc
        try:
            _lock(fd)
            _truncate_partial_tail(fd)
            if taken is not None and taken(self._read_sync(path)):
                return None
            stored = event.model_copy(update={"seq": _last_seq(fd) + 1})
            os.write(fd, (stored.model_dump_json() + "\n").encode("utf-8"))
            os.fsync(fd)
            self._summaries.pop(path, None)
            return stored
        finally:
            _unlock(fd)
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
                # `validate_json` parses and validates in one pass; a second
                # `json.loads` of the same line used to double the cost of a read.
                event = _EVENTS.validate_json(line)
            except ValidationError as exc:
                # A JSON syntax error also arrives as a ValidationError. Re-parse only
                # on the rare failure: a crash during append leaves one partial last
                # line, and that line is dropped; anything else is corruption.
                try:
                    json.loads(line)
                except ValueError as json_exc:
                    if index == len(lines) - 1:
                        break
                    raise SessionCorrupt(f"{path.name}:{index + 1}: {json_exc}") from json_exc
                # Valid JSON but wrong schema: never drop it silently, a newer writer
                # would otherwise lose events on an older reader.
                raise SessionCorrupt(f"{path.name}:{index + 1}: {exc}") from exc
            if isinstance(event, SessionStarted) and event.version not in SUPPORTED_VERSIONS:
                raise SessionCorrupt(
                    f"{path.name}:{index + 1}: unsupported journal version {event.version}"
                )
            events.append(event)
        return events

    def _delete_sync(self, path: Path) -> None:
        try:
            path.unlink()
        except FileNotFoundError as exc:
            raise SessionNotFound(f"session not found: {path.name}") from exc
        self._summaries.pop(path, None)

    def _list_sync(self) -> list[SessionStarted]:
        if not self.root.exists():
            return []
        sessions: list[SessionStarted] = []
        for path in self.root.glob("*.jsonl"):
            try:
                stat = path.stat()
            except OSError:
                continue
            cached = self._summaries.get(path)
            if cached is not None and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
                sessions.append(cached[2])
                continue
            try:
                summary = self._summary_sync(path)
            except (OSError, SessionError):
                continue
            if summary is None:
                continue
            self._summaries[path] = (stat.st_mtime_ns, stat.st_size, summary)
            sessions.append(summary)
        return sorted(sessions, key=lambda event: event.ts, reverse=True)

    def _summary_sync(self, path: Path) -> SessionStarted | None:
        """The header plus the two events that can change a row's name.

        A full `_read_sync` validates every event of every session to list it; the list
        only needs the first event, the last rename and the first question (PERF-06).
        """
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            raise SessionNotFound(f"session not found: {path.name}") from exc
        lines = text.splitlines()
        started: SessionStarted | None = None
        title: str | None = None
        question: str | None = None
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            # `type` is the first field the writer emits; a substring miss means the
            # line cannot be one of the three events this walk cares about.
            interesting = (
                started is None
                or '"session_renamed"' in line
                or (question is None and '"user"' in line)
            )
            if not interesting:
                continue
            try:
                event = _EVENTS.validate_json(line)
            except ValidationError as exc:
                try:
                    json.loads(line)
                except ValueError as json_exc:
                    if index == len(lines) - 1:
                        break
                    raise SessionCorrupt(f"{path.name}:{index + 1}: {json_exc}") from json_exc
                raise SessionCorrupt(f"{path.name}:{index + 1}: {exc}") from exc
            if isinstance(event, SessionStarted):
                if event.version not in SUPPORTED_VERSIONS:
                    raise SessionCorrupt(
                        f"{path.name}:{index + 1}: unsupported journal version {event.version}"
                    )
                if started is None:
                    started = event
            elif isinstance(event, SessionRenamed):
                title = event.title
            elif isinstance(event, UserMessage) and question is None:
                text = _question_text(event.text)
                if text:
                    question = text
        if started is None:
            return None
        if title is not None and title.strip():
            return started.model_copy(update={"title": title})
        if started.title.strip():
            return started
        return started.model_copy(update={"title": question or ""})


__all__ = [
    "FALLBACK_TITLE_CHARS",
    "FORMAT_VERSION",
    "SUPPORTED_VERSIONS",
    "AssistantMessage",
    "Event",
    "HitRef",
    "SessionCorrupt",
    "SessionError",
    "SessionExists",
    "SessionLog",
    "SessionNotFound",
    "SessionRenamed",
    "SessionStarted",
    "ToolCallEvent",
    "ToolResultEvent",
    "UserMessage",
    "effective_title",
]
