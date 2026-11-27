"""Behaviour of `PgSessionLog` against a real Postgres (compose `db`).

The contract these tests pin is the one a browser and the CLI depend on, so they assert
the same things the file log promises: seq assignment, crash-atomic writes, corruption
being loud, listing order and the title a list row shows.
"""

from __future__ import annotations

import asyncio

import psycopg
import pytest
from conftest import DSN, session_id
from ocrrag_core import Citation
from ocrrag_session_jsonl import (
    AssistantMessage,
    HitRef,
    SessionCorrupt,
    SessionError,
    SessionExists,
    SessionNotFound,
    SessionRenamed,
    ToolCallEvent,
    ToolResultEvent,
    UserMessage,
)
from ocrrag_session_pg import PgSessionLog

pytestmark = [pytest.mark.integration, pytest.mark.postgres]


def _citation(chunk_id: str = "chunk-1") -> Citation:
    return Citation(
        document_id="doc-1",
        chunk_id=chunk_id,
        page_from=1,
        page_to=1,
        snippet="фрагмент",
    )


async def test_start_writes_header_at_seq_zero(log) -> None:
    sid = session_id()
    started = await log.start(sid, namespace="ns", pipeline_hash="hash", attrs={"subject": "s-1"})
    assert started.seq == 0
    assert started.version == 2
    events = await log.read(sid)
    assert [event.seq for event in events] == [0]
    assert events[0].type == "session"
    assert events[0].attrs == {"subject": "s-1"}


async def test_start_twice_is_session_exists(log) -> None:
    sid = session_id()
    await log.start(sid, namespace="ns", pipeline_hash="hash")
    with pytest.raises(SessionExists):
        await log.start(sid, namespace="ns", pipeline_hash="hash")


async def test_append_assigns_monotonic_seq_and_ignores_caller_seq(log) -> None:
    sid = session_id()
    await log.start(sid, namespace="ns", pipeline_hash="hash")
    first = await log.append(sid, UserMessage(seq=99, text="первый вопрос"))
    second = await log.append(sid, ToolCallEvent(call_id="c1", name="search", arguments="{}"))
    assert (first.seq, second.seq) == (1, 2)


async def test_append_to_missing_session_is_not_found(log) -> None:
    with pytest.raises(SessionNotFound):
        await log.append(session_id(), UserMessage(text="hi"))


async def test_read_and_delete_missing_session(log) -> None:
    with pytest.raises(SessionNotFound):
        await log.read(session_id())
    with pytest.raises(SessionNotFound):
        await log.delete(session_id())


async def test_invalid_session_id_is_a_typed_error(log) -> None:
    with pytest.raises(SessionError, match="invalid session id"):
        await log.start("../escape", namespace="ns", pipeline_hash="hash")
    with pytest.raises(SessionError, match="invalid session id"):
        await log.read("a b")


async def test_event_roundtrip_keeps_citations_and_steps(log) -> None:
    sid = session_id()
    await log.start(sid, namespace="ns", pipeline_hash="hash")
    await log.append(sid, UserMessage(text="вопрос"))
    await log.append(sid, ToolCallEvent(call_id="c1", name="search", arguments='{"q":"x"}'))
    await log.append(
        sid,
        ToolResultEvent(call_id="c1", hits=(HitRef(chunk_id="c", document_id="d", score=0.9),)),
    )
    await log.append(sid, AssistantMessage(text="ответ", citations=(_citation("c"),)))

    events = await log.read(sid)
    answer = events[-1]
    assert isinstance(answer, AssistantMessage)
    assert [hit.chunk_id for hit in answer.citations] == ["c"]
    steps = [
        (event.seq, event.type)
        for event in events
        if isinstance(event, ToolCallEvent | ToolResultEvent)
    ]
    assert steps == [(2, "tool_call"), (3, "tool_result")]


async def test_history_returns_last_turns(log) -> None:
    sid = session_id()
    await log.start(sid, namespace="ns", pipeline_hash="hash")
    for index in range(3):
        await log.append(sid, UserMessage(text=f"вопрос {index}"))
        await log.append(sid, AssistantMessage(text=f"ответ {index}"))
    turns = await log.history(sid, limit=2)
    assert [(turn.role, turn.text) for turn in turns] == [
        ("user", "вопрос 2"),
        ("assistant", "ответ 2"),
    ]
    assert await log.history(sid, limit=0) == ()


async def test_list_newest_first_and_title_rules(log) -> None:
    named, question = session_id(), session_id()
    await log.start(named, namespace="ns", pipeline_hash="hash", title="Именованный")
    await log.start(question, namespace="ns", pipeline_hash="hash")
    by_id = {entry.session_id: entry for entry in await log.list_sessions()}
    assert by_id[named].title == "Именованный"
    # Header without a title and no question yet: an empty name, not a crash.
    assert by_id[question].title == ""

    await log.append(question, UserMessage(text="  как   оформить  отпуск  "))
    by_id = {entry.session_id: entry for entry in await log.list_sessions()}
    # The question becomes the row name, flattened.
    assert by_id[question].title == "как оформить отпуск"

    await log.append(question, SessionRenamed(title="Отпуск 2026"))
    by_id = {entry.session_id: entry for entry in await log.list_sessions()}
    # The latest rename wins over both the question and an empty header.
    assert by_id[question].title == "Отпуск 2026"


async def test_list_title_falls_back_to_truncated_question(log) -> None:
    sid = session_id()
    await log.start(sid, namespace="ns", pipeline_hash="hash")
    await log.append(sid, UserMessage(text="вопрос " * 30))
    by_id = {entry.session_id: entry for entry in await log.list_sessions()}
    title = by_id[sid].title
    assert title.endswith("…")
    assert len(title) <= 61


async def test_concurrent_first_use_applies_idempotent_ddl(log) -> None:
    # Five fresh journals hit an empty-or-live schema at once: `CREATE TABLE IF NOT
    # EXISTS` is not race-free, so the DDL runs under the shared `ocrrag:schema`
    # advisory lock and every replica lands on the same tables.
    journals = [PgSessionLog(DSN) for _ in range(5)]
    try:
        await asyncio.gather(*(journal.list_sessions() for journal in journals))
        sid = session_id()
        await journals[0].start(sid, namespace="ns", pipeline_hash="hash")
        events = await journals[1].read(sid)
        assert [event.seq for event in events] == [0]
    finally:
        for journal in journals:
            await journal.aclose()


async def test_concurrent_appends_keep_seq_unique(log) -> None:
    sid = session_id()
    await log.start(sid, namespace="ns", pipeline_hash="hash")

    async def add(index: int) -> int:
        event = await log.append(sid, UserMessage(text=f"вопрос {index}"))
        return event.seq

    seqs = await asyncio.gather(*(add(index) for index in range(20)))
    assert sorted(seqs) == list(range(1, 21))


async def test_corrupt_row_is_loud_never_dropped(log) -> None:
    sid = session_id()
    await log.start(sid, namespace="ns", pipeline_hash="hash")
    await log.append(sid, UserMessage(text="вопрос"))
    with psycopg.connect(DSN, connect_timeout=2, autocommit=True) as conn:
        conn.execute(
            "UPDATE session_events SET payload = %s::jsonb WHERE session_id = %s AND seq = 1",
            ('{"type": "user", "seq": 1, "v": 1, "ts": "t", "text": 42}', sid),
        )
    with pytest.raises(SessionCorrupt):
        await log.read(sid)


async def test_unsupported_version_is_loud(log) -> None:
    sid = session_id()
    await log.start(sid, namespace="ns", pipeline_hash="hash")
    with psycopg.connect(DSN, connect_timeout=2, autocommit=True) as conn:
        conn.execute(
            "UPDATE session_events SET payload = jsonb_set(payload, '{version}', '99')"
            " WHERE session_id = %s AND seq = 0",
            (sid,),
        )
    with pytest.raises(SessionCorrupt):
        await log.read(sid)


async def test_delete_cascades_events(log) -> None:
    sid = session_id()
    await log.start(sid, namespace="ns", pipeline_hash="hash")
    await log.append(sid, UserMessage(text="вопрос"))
    await log.delete(sid)
    with pytest.raises(SessionNotFound):
        await log.read(sid)
    with psycopg.connect(DSN, connect_timeout=2) as conn:
        rows = conn.execute(
            "SELECT count(*) FROM session_events WHERE session_id = %s", (sid,)
        ).fetchone()
    assert rows[0] == 0


async def test_append_unless_lets_one_of_two_replicas_write(pg_available: bool) -> None:
    """Two processes closing one turn: the header lock makes the check and the write one."""
    sid = session_id()
    left, right = PgSessionLog(DSN), PgSessionLog(DSN)
    try:
        await left.start(sid, namespace="ns", pipeline_hash="hash")
        await left.append(sid, UserMessage(text="вопрос"))

        def answered(events) -> bool:  # type: ignore[no-untyped-def]
            return any(isinstance(event, AssistantMessage) for event in events)

        results = await asyncio.gather(
            *(
                replica.append_unless(sid, AssistantMessage(text=""), answered)
                for replica in (left, right) * 10
            )
        )

        assert sum(result is not None for result in results) == 1
        events = await left.read(sid)
        assert [event.type for event in events] == ["session", "user", "assistant"]
    finally:
        await left.aclose()
        await right.aclose()
