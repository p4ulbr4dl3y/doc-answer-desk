"""Session log: append-only, tolerant tail, path safety, history and replay."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator, Sequence
from pathlib import Path

import anyio
import pytest
from ocrrag_core import Citation, EscalationInfo, Turn
from ocrrag_lib_fsutil import modes_enforced
from ocrrag_session_jsonl import (
    FALLBACK_TITLE_CHARS,
    FORMAT_VERSION,
    AssistantMessage,
    Event,
    HitRef,
    SessionCorrupt,
    SessionError,
    SessionExists,
    SessionLog,
    SessionNotFound,
    SessionRenamed,
    SessionStarted,
    SessionStore,
    ToolCallEvent,
    ToolResultEvent,
    UserMessage,
    effective_title,
)

# Windows has no POSIX permission bits (ACLs decide): these tests assert what the
# platform cannot hold, so they run where the modes are real.
POSIX_MODES = pytest.mark.skipif(
    not modes_enforced(), reason="POSIX permission bits are not enforced on Windows"
)


@pytest.fixture
def leaky_umask() -> Iterator[None]:
    """`open` would create a 0644 file here; the mode must come from the writer."""
    previous = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(previous)


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


async def test_start_append_read_and_history(tmp_path: Path):
    log = SessionLog(tmp_path / "sessions")
    started = await log.start("s1", namespace="ns", pipeline_hash="h", model="m", title="штрафы")
    assert started.session_id == "s1"

    await log.append("s1", UserMessage(seq=1, text="какой штраф?"))
    await log.append(
        "s1",
        ToolCallEvent(
            seq=2,
            call_id="c1",
            name="search_documents",
            arguments='{"query": "штраф"}',
        ),
    )
    await log.append(
        "s1",
        ToolResultEvent(
            seq=3,
            call_id="c1",
            hits=(HitRef(chunk_id="d:2", document_id="d", score=0.9),),
        ),
    )
    citation = Citation(
        document_id="d", chunk_id="d:2", page_from=3, page_to=3, snippet="штраф 500"
    )
    await log.append(
        "s1",
        AssistantMessage(seq=4, text="Штраф 500 [d:2]", citations=(citation,)),
    )

    events = await log.read("s1")
    assert [event.type for event in events] == [
        "session",
        "user",
        "tool_call",
        "tool_result",
        "assistant",
    ]
    last = events[-1]
    assert isinstance(last, AssistantMessage)
    assert last.citations == (citation,)

    history = await log.history("s1")
    assert history == (
        Turn(role="user", text="какой штраф?"),
        Turn(role="assistant", text="Штраф 500 [d:2]", citations=(citation,)),
    )
    assert await log.history("s1", limit=1) == (
        Turn(role="assistant", text="Штраф 500 [d:2]", citations=(citation,)),
    )
    assert await log.history("s1", limit=0) == ()

    sessions = await log.list_sessions()
    assert [session.session_id for session in sessions] == ["s1"]


async def test_replay_rebuilds_dialogue_and_keeps_first_turn_citation(tmp_path: Path):
    log = SessionLog(tmp_path)
    await log.start("s", namespace="ns", pipeline_hash="h")
    first_citation = Citation(
        document_id="d", chunk_id="d:1", page_from=0, page_to=0, snippet="аренда 100"
    )
    await log.append("s", UserMessage(seq=1, text="аренда?"))
    await log.append("s", AssistantMessage(seq=2, text="100 [d:1]", citations=(first_citation,)))
    await log.append("s", UserMessage(seq=3, text="а штраф?"))
    await log.append("s", AssistantMessage(seq=4, text="500 [d:2]"))

    events = await log.read("s")
    dialogue = [event for event in events if isinstance(event, UserMessage | AssistantMessage)]
    assert [event.text for event in dialogue] == ["аренда?", "100 [d:1]", "а штраф?", "500 [d:2]"]
    first_reply = dialogue[1]
    assert isinstance(first_reply, AssistantMessage)
    assert first_reply.citations[0].chunk_id == "d:1"

    history = await log.history("s", limit=3)
    assert [turn.text for turn in history] == ["100 [d:1]", "а штраф?", "500 [d:2]"]
    assert history[0].citations[0].chunk_id == "d:1", "earlier evidence survives history()"


@pytest.mark.parametrize("session_id", ["../x", "a/b", "", ".hidden", "a" * 129])
def test_path_traversal_and_bad_ids_are_rejected(tmp_path: Path, session_id: str):
    with pytest.raises(SessionError):
        SessionLog(tmp_path).path(session_id)


async def test_duplicate_start_and_missing_session_are_typed(tmp_path: Path):
    log = SessionLog(tmp_path)
    await log.start("s", namespace="ns", pipeline_hash="h")
    with pytest.raises(SessionExists):
        await log.start("s", namespace="ns", pipeline_hash="h")
    with pytest.raises(SessionNotFound):
        await log.read("missing")
    with pytest.raises(SessionNotFound):
        await log.append("missing", UserMessage(seq=1, text="q"))


async def test_delete_removes_the_journal_and_missing_is_typed(tmp_path: Path):
    log = SessionLog(tmp_path)
    assert isinstance(log, SessionStore)
    await log.start("s", namespace="ns", pipeline_hash="h")

    await log.delete("s")

    assert await log.list_sessions() == []
    with pytest.raises(SessionNotFound):
        await log.read("s")
    with pytest.raises(SessionNotFound):
        await log.delete("s")


async def test_append_assigns_monotonic_seq(tmp_path: Path):
    log = SessionLog(tmp_path)
    await log.start("s", namespace="ns", pipeline_hash="h")

    first = await log.append("s", UserMessage(seq=42, text="a"))
    second = await log.append("s", UserMessage(seq=42, text="b"))

    assert (first.seq, second.seq) == (1, 2), "caller seq is ignored, log assigns it"
    events = await log.read("s")
    assert [event.seq for event in events] == [0, 1, 2]


async def test_truncated_last_line_is_dropped(tmp_path: Path):
    log = SessionLog(tmp_path)
    await log.start("s", namespace="ns", pipeline_hash="h")
    await log.append("s", UserMessage(seq=1, text="q"))
    with log.path("s").open("a", encoding="utf-8") as handle:
        handle.write('{"v":1,"type":"assistant"')

    events = await log.read("s")
    assert [event.type for event in events] == ["session", "user"]

    stored = await log.append("s", UserMessage(text="after crash"))
    assert stored.seq == 2, "seq resumes after the last complete line"


async def test_valid_json_with_unknown_schema_is_an_error_at_the_tail(tmp_path: Path):
    log = SessionLog(tmp_path)
    await log.start("s", namespace="ns", pipeline_hash="h")
    with log.path("s").open("a", encoding="utf-8") as handle:
        handle.write('{"v":2,"type":"future_event","seq":1}\n')

    with pytest.raises(SessionCorrupt, match="future_event"):
        await log.read("s")


async def test_corrupt_middle_line_is_an_error(tmp_path: Path):
    log = SessionLog(tmp_path)
    started = await log.start("s", namespace="ns", pipeline_hash="h")
    path = log.path("s")
    path.write_text(
        started.model_dump_json()
        + "\nnot json\n"
        + UserMessage(seq=1, text="q").model_dump_json()
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(SessionCorrupt):
        await log.read("s")


async def test_start_persists_application_attrs(tmp_path: Path):
    """The header is the schema-stable place for app metadata such as the owner subject."""
    log = SessionLog(tmp_path / "sessions")
    await log.start("s1", namespace="ns", pipeline_hash="h", attrs={"subject": "token:alice"})

    events = await log.read("s1")
    assert events[0].attrs == {"subject": "token:alice"}


async def test_a_new_journal_states_its_format_version(tmp_path: Path):
    """The header is how an older reader knows which rules apply to the rest of the file."""
    log = SessionLog(tmp_path)
    await log.start("s", namespace="ns", pipeline_hash="h")

    events = await log.read("s")
    started = events[0]
    assert isinstance(started, SessionStarted)
    assert started.version == FORMAT_VERSION == 2
    raw = log.path("s").read_text(encoding="utf-8").splitlines()[0]
    assert '"version":2' in raw, "the version is on the first line, not only in memory"


async def test_a_v1_journal_without_a_version_is_read_as_v1(tmp_path: Path):
    log = SessionLog(tmp_path)
    legacy = {
        "v": 1,
        "seq": 0,
        "ts": "2026-01-01T00:00:00+00:00",
        "type": "session",
        "session_id": "s",
        "namespace": "ns",
        "pipeline_hash": "h",
        "title": "старый диалог",
    }
    log.path("s").write_text(
        json.dumps(legacy, ensure_ascii=False)
        + "\n"
        + UserMessage(seq=1, text="вопрос").model_dump_json()
        + "\n",
        encoding="utf-8",
    )

    events = await log.read("s")
    assert isinstance(events[0], SessionStarted)
    assert events[0].version == 1
    assert [event.type for event in events] == ["session", "user"]
    assert await log.history("s") == (Turn(role="user", text="вопрос"),)


async def test_answer_verdicts_round_trip_through_the_journal(tmp_path: Path):
    """The journal keeps the verdicts a live answer carried, not only its text."""
    log = SessionLog(tmp_path)
    await log.start("s", namespace="ns", pipeline_hash="h")
    escalation = EscalationInfo(
        answerer="deep",
        outcome="refused",
        first_refusal="ОТКАЗ: нет данных",
        prior_chunks=2,
        seconds=1.5,
    )
    await log.append(
        "s",
        AssistantMessage(
            text="ОТКАЗ: искал синонимы",
            grounding="auto",
            refused=True,
            truncated=True,
            escalation=escalation,
        ),
    )

    stored = (await log.read("s"))[-1]
    assert isinstance(stored, AssistantMessage)
    assert stored.grounding == "auto"
    assert stored.refused is True
    assert stored.truncated is True
    assert stored.escalation == escalation


async def test_an_old_assistant_line_reads_with_answer_defaults(tmp_path: Path):
    """Additive fields: a journal written before them existed needs no migration."""
    log = SessionLog(tmp_path)
    await log.start("s", namespace="ns", pipeline_hash="h")
    legacy = {
        "v": 2,
        "seq": 1,
        "ts": "2026-01-01T00:00:00+00:00",
        "type": "assistant",
        "text": "старый ответ",
        "citations": [],
        "attrs": {},
    }
    with log.path("s").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(legacy, ensure_ascii=False) + "\n")

    stored = (await log.read("s"))[-1]
    assert isinstance(stored, AssistantMessage)
    assert stored.text == "старый ответ"
    assert stored.grounding == "answerer"
    assert stored.refused is None
    assert stored.truncated is False
    assert stored.escalation is None


async def test_a_future_format_version_is_refused_instead_of_guessed(tmp_path: Path):
    log = SessionLog(tmp_path)
    future = {
        "v": 1,
        "seq": 0,
        "ts": "2026-01-01T00:00:00+00:00",
        "type": "session",
        "version": 99,
        "session_id": "s",
        "namespace": "ns",
        "pipeline_hash": "h",
    }
    log.path("s").write_text(json.dumps(future) + "\n", encoding="utf-8")

    with pytest.raises(SessionCorrupt, match="unsupported journal version 99"):
        await log.read("s")


async def test_the_last_rename_sets_the_title_and_keeps_the_header(tmp_path: Path):
    log = SessionLog(tmp_path)
    await log.start("s", namespace="ns", pipeline_hash="h", title="первый вопрос")
    await log.append("s", SessionRenamed(title="штрафы"))
    await log.append("s", SessionRenamed(title="штрафы и пени"))

    listed = await log.list_sessions()
    assert [session.title for session in listed] == ["штрафы и пени"]
    events = await log.read("s")
    assert isinstance(events[0], SessionStarted)
    assert events[0].title == "первый вопрос", "history stays intact, only the view moves"
    assert effective_title(events, events[0].title) == "штрафы и пени"


def test_effective_title_falls_back_to_the_header():
    started = SessionStarted(session_id="s", namespace="ns", pipeline_hash="h", title="акт")
    assert effective_title([], started.title) == "акт"
    assert effective_title([started], started.title) == "акт"


async def test_a_dialogue_without_a_title_is_named_by_its_first_question(tmp_path: Path):
    log = SessionLog(tmp_path)
    await log.start("s", namespace="ns", pipeline_hash="h", title="")
    await log.append("s", UserMessage(text="какие сроки оплаты в договоре?"))
    await log.append("s", AssistantMessage(text="тридцать дней"))

    listed = await log.list_sessions()
    assert [session.title for session in listed] == ["какие сроки оплаты в договоре?"]


def test_a_question_too_long_for_a_row_is_cut_with_an_ellipsis():
    question = "что " * 40
    started = SessionStarted(session_id="s", namespace="ns", pipeline_hash="h", title="")
    title = effective_title([started, UserMessage(text=question)], started.title)

    assert len(title) <= FALLBACK_TITLE_CHARS + 1, "the row keeps room for the ellipsis"
    assert title.endswith("\u2026")
    assert "\n" not in title


def test_a_question_that_wraps_still_names_one_row():
    started = SessionStarted(session_id="s", namespace="ns", pipeline_hash="h", title="   ")
    title = effective_title([started, UserMessage(text="  где\n лежит\tакт?  ")], started.title)

    assert title == "где лежит акт?"


def test_a_journal_with_neither_title_nor_question_stays_nameless():
    started = SessionStarted(session_id="s", namespace="ns", pipeline_hash="h")

    assert effective_title([started], started.title) == ""


@POSIX_MODES
async def test_a_journal_and_its_directory_are_owner_only(
    tmp_path: Path, leaky_umask: None
) -> None:
    root = tmp_path / "sessions"
    log = SessionLog(root)

    await log.start("s1", namespace="ns", pipeline_hash="h", model="m")

    assert _mode(log.path("s1")) == 0o600
    assert _mode(root) == 0o700


@POSIX_MODES
async def test_appending_tightens_an_existing_permissive_journal(
    tmp_path: Path, leaky_umask: None
) -> None:
    log = SessionLog(tmp_path)
    await log.start("s1", namespace="ns", pipeline_hash="h", model="m")
    path = log.path("s1")
    os.chmod(path, 0o644)

    await log.append("s1", UserMessage(seq=1, text="какой штраф?"))

    assert _mode(path) == 0o600, "an existing 0644 journal must not stay world-readable"


async def test_append_unless_decides_and_writes_as_one_step(tmp_path: Path) -> None:
    log = SessionLog(tmp_path)
    await log.start("s", namespace="ns", pipeline_hash="h")
    await log.append("s", UserMessage(text="вопрос"))

    def answered(events: Sequence[Event]) -> bool:
        return any(isinstance(event, AssistantMessage) for event in events)

    # Twenty closers at once: each reads, decides and appends. Done as three calls, more
    # than one of them finds the dialogue unanswered.
    results: list[Event | None] = []

    async def close() -> None:
        results.append(await log.append_unless("s", AssistantMessage(text=""), answered))

    async with anyio.create_task_group() as tasks:
        for _ in range(20):
            tasks.start_soon(close)

    written = [event for event in results if event is not None]
    assert len(written) == 1, "one ending, however many asked"
    events = await log.read("s")
    assert [event.type for event in events] == ["session", "user", "assistant"]
    assert written[0].seq == 2


async def test_append_unless_on_a_missing_session_is_not_found(tmp_path: Path) -> None:
    log = SessionLog(tmp_path)
    with pytest.raises(SessionNotFound):
        await log.append_unless("nope", AssistantMessage(text=""), lambda events: False)
