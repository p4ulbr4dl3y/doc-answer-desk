"""Chat use case: journaling, history hand-off and session identity."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import anyio
import pytest
from ocrrag_core import (
    Answer,
    AnswerCompleted,
    AnswerOptions,
    Citation,
    ConfigError,
    EscalationInfo,
    Hit,
    HitsFound,
    Registry,
    StepStarted,
    StoreFilter,
    TransientError,
    Turn,
)
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_services import (
    LOCAL_PRINCIPAL,
    AgentStepView,
    ChatService,
    Forbidden,
    PipelineService,
    Principal,
    SessionMessage,
    SessionNotFound,
    list_sessions,
)
from ocrrag_session_jsonl import (
    AssistantMessage,
    Event,
    SessionError,
    SessionExists,
    SessionLog,
    SessionRenamed,
    SessionStarted,
    SessionStore,
    UserMessage,
    effective_title,
)

SPEC = """
version: "2"
corpus: test
corpus_version: v1
stages:
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""


class RecordingAnswerer(FakeAnswerer):
    """Remembers the history it was given, so continuity is asserted, not assumed."""

    def __init__(self) -> None:
        super().__init__()
        self.histories: list[tuple[Turn, ...]] = []

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        self.histories.append(tuple(opts.history))
        return await super().answer(query, hits, opts)


def _spec(tmp_path: Path) -> Path:
    path = tmp_path / "pipeline.yaml"
    path.write_text(SPEC, encoding="utf-8")
    return path


def _registry(answerer: FakeAnswerer) -> Registry:
    registry = Registry()
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", answerer)
    return registry


class MemorySessionStore:
    """A `SessionStore` without a filesystem: the use case must depend on the protocol."""

    def __init__(self) -> None:
        self._journals: dict[str, list[Event]] = {}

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
        if session_id in self._journals:
            raise SessionExists(f"session already exists: {session_id}")
        started = SessionStarted(
            session_id=session_id,
            namespace=namespace,
            pipeline_hash=pipeline_hash,
            model=model,
            title=title,
            attrs=dict(attrs or {}),
        )
        self._journals[session_id] = [started]
        return started

    async def append(self, session_id: str, event: Event) -> Event:
        journal = self._journal(session_id)
        stored = event.model_copy(update={"seq": len(journal)})
        journal.append(stored)
        return stored

    async def append_unless(
        self, session_id: str, event: Event, taken: Callable[[Sequence[Event]], bool]
    ) -> Event | None:
        # One event loop and no await between the check and the write: that is the lock.
        if taken(self._journal(session_id)):
            return None
        return await self.append(session_id, event)

    async def read(self, session_id: str) -> list[Event]:
        return list(self._journal(session_id))

    async def history(self, session_id: str, *, limit: int = 10) -> tuple[Turn, ...]:
        turns: list[Turn] = []
        for event in self._journal(session_id):
            if isinstance(event, UserMessage):
                turns.append(Turn(role="user", text=event.text))
            elif isinstance(event, AssistantMessage):
                turns.append(Turn(role="assistant", text=event.text, citations=event.citations))
        if limit <= 0:
            return ()
        return tuple(turns[-limit:])

    async def list_sessions(self) -> list[SessionStarted]:
        entries: list[SessionStarted] = []
        for journal in self._journals.values():
            if not journal or not isinstance(journal[0], SessionStarted):
                continue
            started = journal[0]
            entries.append(
                started.model_copy(update={"title": effective_title(journal, started.title)})
            )
        return sorted(entries, key=lambda event: event.ts, reverse=True)

    async def delete(self, session_id: str) -> None:
        try:
            del self._journals[session_id]
        except KeyError as exc:
            raise SessionNotFound(f"session not found: {session_id}") from exc

    def _journal(self, session_id: str) -> list[Event]:
        try:
            return self._journals[session_id]
        except KeyError as exc:
            raise SessionNotFound(f"session not found: {session_id}") from exc


async def test_ask_journals_turns_and_passes_history(tmp_path: Path) -> None:
    answerer = RecordingAnswerer()
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором.", encoding="utf-8")
    sessions = tmp_path / "sessions"
    registry = _registry(answerer)
    spec = _spec(tmp_path)

    async with await PipelineService.open(spec, registry=registry) as pipeline:
        await pipeline.ingest_paths(LOCAL_PRINCIPAL, [document])

    async with await ChatService.open(spec, sessions_root=sessions, registry=registry) as chat:
        first = await chat.ask(LOCAL_PRINCIPAL, "s1", "кто подписал акт")
        second = await chat.ask(LOCAL_PRINCIPAL, "s1", "а когда?")

    assert first.citations
    assert second.text
    assert answerer.histories[0] == ()
    assert [turn.role for turn in answerer.histories[1]] == ["user", "assistant"]
    assert answerer.histories[1][0].text == "кто подписал акт"
    assert answerer.histories[1][1].citations == first.citations

    events = await SessionLog(sessions).read("s1")
    assert [event.type for event in events] == [
        "session",
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert events[0].title == "кто подписал акт"

    listed = await chat.list_sessions(LOCAL_PRINCIPAL)
    assert [item.session_id for item in listed] == ["s1"]
    assert listed[0].namespace == chat.namespace


async def test_attach_reuses_an_already_open_pipeline(tmp_path: Path) -> None:
    """The HTTP adapter builds one service and hands it to the chat use case."""
    sessions = tmp_path / "sessions"
    registry = _registry(FakeAnswerer())

    async with await PipelineService.open(_spec(tmp_path), registry=registry) as pipeline:
        chat = ChatService.attach(pipeline, sessions)
        answer = await chat.ask(LOCAL_PRINCIPAL, "s1", "вопрос")

        assert answer.text
        assert chat.namespace == pipeline.namespace

    assert [item.session_id for item in await chat.list_sessions(LOCAL_PRINCIPAL)] == ["s1"]


async def test_session_operations_run_on_an_injected_store(tmp_path: Path) -> None:
    """The use case talks to `SessionStore`; an in-memory adapter must be enough."""
    log = MemorySessionStore()
    assert isinstance(log, SessionStore)

    async with await PipelineService.open(
        _spec(tmp_path), registry=_registry(FakeAnswerer())
    ) as pipeline:
        chat = ChatService(pipeline, log)
        await chat.ask(LOCAL_PRINCIPAL, "s1", "первый вопрос")
        await chat.ask(LOCAL_PRINCIPAL, "s1", "второй вопрос")

        assert [item.session_id for item in await chat.list_sessions(LOCAL_PRINCIPAL)] == ["s1"]
        detail = await chat.read_session(LOCAL_PRINCIPAL, "s1")
        assert [message.role for message in detail.messages] == [
            "user",
            "assistant",
            "user",
            "assistant",
        ]

        renamed = await chat.rename_session(LOCAL_PRINCIPAL, "s1", "про акт")
        assert renamed.title == "про акт"
        await chat.delete_session(LOCAL_PRINCIPAL, "s1")

        with pytest.raises(SessionNotFound):
            await chat.read_session(LOCAL_PRINCIPAL, "s1")
        assert await chat.list_sessions(LOCAL_PRINCIPAL) == ()


async def test_session_survives_a_pipeline_revision_with_the_same_index(tmp_path: Path) -> None:
    """Swapping the answerer keeps the evidence, so the conversation continues."""
    sessions = tmp_path / "sessions"
    answerer = RecordingAnswerer()
    spec = _spec(tmp_path)
    async with await PipelineService.open(spec, registry=_registry(answerer)) as pipeline:
        namespace = pipeline.namespace
    # A journal written by another revision: same index, different runtime identity.
    await SessionLog(sessions).start(
        "s1", namespace=namespace, pipeline_hash="previous-revision", title="старый вопрос"
    )

    async with await ChatService.open(
        spec, sessions_root=sessions, registry=_registry(answerer)
    ) as chat:
        answer = await chat.ask(LOCAL_PRINCIPAL, "s1", "второй вопрос")

    assert answer.text
    events = await SessionLog(sessions).read("s1")
    assert [event.type for event in events] == ["session", "user", "assistant"]


async def test_session_of_another_pipeline_is_rejected_before_writing(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    await SessionLog(sessions).start("s1", namespace="other", pipeline_hash="deadbeef")
    answerer = RecordingAnswerer()

    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(answerer)
    ) as chat:
        with pytest.raises(ConfigError, match="belongs to other"):
            await chat.ask(LOCAL_PRINCIPAL, "s1", "вопрос")

    events = await SessionLog(sessions).read("s1")
    assert [event.type for event in events] == ["session"]
    assert answerer.histories == []


async def test_empty_query_does_not_create_a_session(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(RecordingAnswerer())
    ) as chat:
        with pytest.raises(ConfigError, match="query is empty"):
            await chat.ask(LOCAL_PRINCIPAL, "s1", "   ")

    assert await chat.list_sessions(LOCAL_PRINCIPAL) == ()


async def test_an_oversized_filter_does_not_create_a_session(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    flt = StoreFilter(document_ids=tuple(f"doc-{number}" for number in range(201)))
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(RecordingAnswerer())
    ) as chat:
        with pytest.raises(ConfigError, match="at most 200 document ids"):
            await chat.ask(LOCAL_PRINCIPAL, "s1", "акт", flt=flt)

    assert await chat.list_sessions(LOCAL_PRINCIPAL) == ()


async def test_invalid_session_id_is_a_typed_error(tmp_path: Path) -> None:
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=tmp_path / "sessions", registry=_registry(FakeAnswerer())
    ) as chat:
        with pytest.raises(SessionError):
            await chat.ask(LOCAL_PRINCIPAL, "../escape", "вопрос")


async def test_list_sessions_on_a_missing_root_is_empty(tmp_path: Path) -> None:
    assert await list_sessions(LOCAL_PRINCIPAL, tmp_path / "missing") == ()


ALICE = Principal(
    subject="token:alice", scopes=frozenset({"ask", "ingest", "sessions:read"}), kind="token"
)
BOB = Principal(
    subject="token:bob", scopes=frozenset({"ask", "ingest", "sessions:read"}), kind="token"
)


async def test_a_token_principal_does_not_see_a_foreign_session(tmp_path: Path) -> None:
    """A foreign dialogue answers 404, not 403: ids must not be enumerable (ADR-0021)."""
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await chat.ask(ALICE, "s1", "вопрос")

        with pytest.raises(SessionNotFound):
            await chat.ask(BOB, "s1", "а что там?")

    assert [item.session_id for item in await chat.list_sessions(ALICE)] == ["s1"]
    assert await chat.list_sessions(BOB) == ()
    # The local principal owns the node: the CLI keeps listing everything.
    assert [item.session_id for item in await chat.list_sessions(LOCAL_PRINCIPAL)] == ["s1"]


async def test_a_journal_without_an_owner_stays_local(tmp_path: Path) -> None:
    """Files written before ADR-0021 have no subject: the CLI reads them, tokens do not."""
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await SessionLog(sessions).start("legacy", namespace=chat.namespace, pipeline_hash="h")

        with pytest.raises(SessionNotFound):
            await chat.ask(ALICE, "legacy", "вопрос")

    assert [item.session_id for item in await chat.list_sessions(LOCAL_PRINCIPAL)] == ["legacy"]


async def test_a_missing_scope_fails_before_writing(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    reader = Principal(subject="token:reader", scopes=frozenset({"sessions:read"}), kind="token")
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        with pytest.raises(Forbidden, match="ask"):
            await chat.ask(reader, "s1", "вопрос")

    assert await chat.list_sessions(LOCAL_PRINCIPAL) == ()


async def test_a_foreign_session_in_another_namespace_is_404_not_400(tmp_path: Path) -> None:
    """Ownership is checked first: a 400 would leak the namespace and confirm existence."""
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await SessionLog(sessions).start(
            "foreign", namespace="other-index", pipeline_hash="h", attrs={"subject": BOB.subject}
        )
        with pytest.raises(SessionNotFound):
            await chat.ask(ALICE, "foreign", "вопрос")


async def test_a_legacy_session_in_another_namespace_is_404_for_a_token(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await SessionLog(sessions).start("legacy", namespace="other-index", pipeline_hash="h")
        with pytest.raises(SessionNotFound):
            await chat.ask(ALICE, "legacy", "вопрос")


async def test_read_session_returns_the_dialogue_in_order(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(RecordingAnswerer())
    ) as chat:
        first = await chat.ask(LOCAL_PRINCIPAL, "s1", "кто подписал акт")
        await chat.ask(LOCAL_PRINCIPAL, "s1", "а когда?")

    detail = await chat.read_session(LOCAL_PRINCIPAL, "s1")

    assert detail.session.session_id == "s1"
    assert [message.role for message in detail.messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert [message.text for message in detail.messages[:2]] == ["кто подписал акт", first.text]
    assert detail.messages[1].citations == first.citations
    assert detail.messages[0].citations == ()
    assert detail.next_before is None


async def test_read_session_pages_towards_the_start(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        for query in ("первый", "второй", "третий"):
            await chat.ask(LOCAL_PRINCIPAL, "s1", query)

    newest = await chat.read_session(LOCAL_PRINCIPAL, "s1", limit=2)
    older = await chat.read_session(LOCAL_PRINCIPAL, "s1", limit=2, before=newest.next_before)
    start = await chat.read_session(LOCAL_PRINCIPAL, "s1", limit=2, before=older.next_before)

    assert [message.role for message in newest.messages] == ["user", "assistant"]
    assert newest.messages[0].text == "третий"
    assert newest.next_before is not None
    # A page says which question it starts at: the third question is `3` while reading the
    # newest page and `3` again after the older ones have loaded.
    assert newest.questions_before == 2
    assert older.messages[0].text == "второй"
    assert older.next_before is not None
    assert older.questions_before == 1
    assert start.messages[0].text == "первый"
    assert start.next_before is None
    assert start.questions_before == 0


async def test_list_session_page_walks_backwards_by_cursor(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        for session_id in ("s1", "s2", "s3"):
            await chat.ask(LOCAL_PRINCIPAL, session_id, "вопрос")

    first = await chat.list_session_page(LOCAL_PRINCIPAL, limit=2)
    second = await chat.list_session_page(LOCAL_PRINCIPAL, limit=2, before=first.next_before)

    assert [item.session_id for item in first.sessions] == ["s3", "s2"]
    assert first.next_before == "s2"
    assert [item.session_id for item in second.sessions] == ["s1"]
    assert second.next_before is None


async def test_an_unknown_cursor_is_rejected(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await chat.ask(LOCAL_PRINCIPAL, "s1", "вопрос")

    with pytest.raises(ConfigError, match="unknown session cursor"):
        await chat.list_session_page(LOCAL_PRINCIPAL, before="missing")


async def test_the_history_is_searchable_by_the_name_it_prints(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await chat.ask(LOCAL_PRINCIPAL, "s1", "какие сроки оплаты в договоре?")
        await chat.ask(LOCAL_PRINCIPAL, "s2", "кто подписал приказ о премии?")
        await chat.ask(LOCAL_PRINCIPAL, "s3", "ПРИКАЗ об отпуске")

    found = await chat.list_session_page(LOCAL_PRINCIPAL, q="прик")

    # Case does not matter, and the answer is the whole history, not the first page.
    assert [item.session_id for item in found.sessions] == ["s3", "s2"]
    assert found.next_before is None

    # Words may be typed in any order and need not be adjacent.
    words = await chat.list_session_page(LOCAL_PRINCIPAL, q="ПРИКАЗ отпуск")
    assert [item.session_id for item in words.sessions] == ["s3"]


async def test_a_search_narrows_the_set_before_the_cursor(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        for session_id, question in (
            ("s1", "приказ о премии"),
            ("s2", "сроки оплаты"),
            ("s3", "приказ об отпуске"),
            ("s4", "приказ о командировке"),
        ):
            await chat.ask(LOCAL_PRINCIPAL, session_id, question)

    first = await chat.list_session_page(LOCAL_PRINCIPAL, q="приказ", limit=2)
    second = await chat.list_session_page(
        LOCAL_PRINCIPAL, q="приказ", limit=2, before=first.next_before
    )

    # Three matches, two pages: the cursor walks the filtered set, so a non-matching
    # dialogue in between cannot end the search early.
    assert [item.session_id for item in first.sessions] == ["s4", "s3"]
    assert first.next_before == "s3"
    assert [item.session_id for item in second.sessions] == ["s1"]
    assert second.next_before is None


async def test_an_empty_search_returns_everything(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await chat.ask(LOCAL_PRINCIPAL, "s1", "вопрос")

    for query in ("", "   ", None):
        page = await chat.list_session_page(LOCAL_PRINCIPAL, q=query)
        assert [item.session_id for item in page.sessions] == ["s1"]


async def test_a_search_that_matches_nothing_is_an_empty_page(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await chat.ask(LOCAL_PRINCIPAL, "s1", "вопрос про отпуск")

    page = await chat.list_session_page(LOCAL_PRINCIPAL, q="газпром")

    assert page.sessions == ()
    assert page.next_before is None


async def test_an_oversized_search_is_rejected(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        with pytest.raises(ConfigError, match="q must be at most"):
            await chat.list_session_page(LOCAL_PRINCIPAL, q="я" * 201)


async def test_a_page_limit_is_bounded(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        with pytest.raises(ConfigError, match="limit"):
            await chat.list_session_page(LOCAL_PRINCIPAL, limit=0)
        with pytest.raises(ConfigError, match="limit"):
            await chat.read_session(LOCAL_PRINCIPAL, "s1", limit=201)


async def test_a_foreign_session_cannot_be_read(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await chat.ask(ALICE, "s1", "вопрос")

    with pytest.raises(SessionNotFound):
        await chat.read_session(BOB, "s1")
    assert (await chat.list_session_page(BOB)).sessions == ()
    assert [item.session_id for item in (await chat.list_session_page(ALICE)).sessions] == ["s1"]


async def test_reading_sessions_needs_the_scope(tmp_path: Path) -> None:
    reader = Principal(subject="token:reader", scopes=frozenset(), kind="token")
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=tmp_path / "sessions", registry=_registry(FakeAnswerer())
    ) as chat:
        with pytest.raises(Forbidden, match="sessions:read"):
            await chat.read_session(reader, "s1")
        with pytest.raises(Forbidden, match="sessions:read"):
            await chat.list_session_page(reader)


class WindowAnswerer(FakeAnswerer):
    """Remembers how many hits reached the answerer."""

    def __init__(self) -> None:
        super().__init__()
        self.windows: list[int] = []

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        self.windows.append(len(hits))
        return await super().answer(query, hits, opts)


async def test_ask_window_is_forwarded_within_a_session(tmp_path: Path) -> None:
    answerer = WindowAnswerer()
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором.", encoding="utf-8")
    sessions = tmp_path / "sessions"
    registry = _registry(answerer)
    spec = _spec(tmp_path)

    async with await PipelineService.open(spec, registry=registry) as pipeline:
        await pipeline.ingest_paths(LOCAL_PRINCIPAL, [document])

    async with await ChatService.open(spec, sessions_root=sessions, registry=registry) as chat:
        await chat.ask(LOCAL_PRINCIPAL, "s1", "кто подписал", k=1, candidates=4)

    assert answerer.windows == [1]


async def test_a_bad_window_does_not_create_a_session(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        with pytest.raises(ConfigError, match="k must be"):
            await chat.ask(LOCAL_PRINCIPAL, "s1", "вопрос", k=51)
        with pytest.raises(ConfigError, match="candidates must be"):
            await chat.ask(LOCAL_PRINCIPAL, "s1", "вопрос", candidates=201)

    assert await chat.list_sessions(LOCAL_PRINCIPAL) == ()


class SearchingAnswerer(FakeAnswerer):
    """Reports two searches, the way the agent plugin does, before answering."""

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        sink = opts.progress
        assert sink is not None
        fragments = tuple(
            Citation(
                document_id=found.chunk.document_id,
                chunk_id=found.chunk.id,
                page_from=found.chunk.page_from,
                page_to=found.chunk.page_to,
                snippet=found.chunk.text[:40],
            )
            for found in hits[:1]
        )
        for step, term in enumerate(("директор", "подписал"), 1):
            sink(StepStarted(step=step, kind="tool_search", query=term))
            sink(HitsFound(step=step, kind="tool_search", query=term, hits=fragments))
        return await super().answer(query, hits, opts)


async def test_steps_survive_a_reload(tmp_path: Path) -> None:
    """A journal keeps how the answer was found, not only the answer text."""
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором.", encoding="utf-8")
    sessions = tmp_path / "sessions"
    registry = _registry(SearchingAnswerer())
    spec = _spec(tmp_path)

    async with await PipelineService.open(spec, registry=registry) as pipeline:
        await pipeline.ingest_paths(LOCAL_PRINCIPAL, [document])

    async with await ChatService.open(spec, sessions_root=sessions, registry=registry) as chat:
        await chat.ask(LOCAL_PRINCIPAL, "s1", "кто подписал акт")

    events = await SessionLog(sessions).read("s1")
    assert [event.type for event in events] == [
        "session",
        "user",
        "tool_call",
        "tool_result",
        "tool_call",
        "tool_result",
        "assistant",
    ]

    detail = await chat.read_session(LOCAL_PRINCIPAL, "s1")
    answer = detail.messages[-1]
    assert answer.role == "assistant"
    assert answer.steps == (
        AgentStepView(step=1, kind="tool_search", query="директор", hits=1),
        AgentStepView(step=2, kind="tool_search", query="подписал", hits=1),
    )
    assert detail.messages[0].steps == (), "a question carries no steps"


class FlaggedAnswerer(FakeAnswerer):
    """Answers with every verdict the journal used to drop, plus a step without hits."""

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        sink = opts.progress
        assert sink is not None
        sink(StepStarted(step=1, kind="tool_search", query="пусто"))
        answer = await super().answer(query, hits, opts)
        return answer.model_copy(
            update={
                "refused": True,
                "grounding": "auto",
                "escalation": EscalationInfo(
                    answerer="deep",
                    outcome="answered",
                    first_refusal="ОТКАЗ: нет данных",
                    prior_chunks=2,
                    seconds=1.5,
                ),
                "attrs": {"model": "fake"},
            }
        )


async def test_answer_verdicts_and_empty_steps_survive_a_reload(tmp_path: Path) -> None:
    """A reloaded turn says the same thing a live one did: refusal, deep search."""
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором.", encoding="utf-8")
    sessions = tmp_path / "sessions"
    registry = _registry(FlaggedAnswerer())
    spec = _spec(tmp_path)

    async with await PipelineService.open(spec, registry=registry) as pipeline:
        await pipeline.ingest_paths(LOCAL_PRINCIPAL, [document])

    async with await ChatService.open(spec, sessions_root=sessions, registry=registry) as chat:
        answer = await chat.ask(LOCAL_PRINCIPAL, "s1", "кто подписал акт")

    events = await SessionLog(sessions).read("s1")
    stored = events[-1]
    assert isinstance(stored, AssistantMessage)
    assert stored.refused is True
    assert stored.grounding == "auto"
    assert stored.escalation == answer.escalation
    assert stored.attrs == {"model": "fake", "ocrrag.question_seq": "1"}

    detail = await chat.read_session(LOCAL_PRINCIPAL, "s1")
    message = detail.messages[-1]
    assert message.refused is True
    assert message.grounding == "auto"
    assert message.escalation == answer.escalation
    assert message.attrs == {"model": "fake", "ocrrag.question_seq": "1"}
    assert message.steps == (AgentStepView(step=1, kind="tool_search", query="пусто", hits=0),), (
        "a step without hits is still how the answer was reached"
    )


def test_session_message_projects_every_answer_field() -> None:
    """A new `Answer` field cannot be visible live and missing from a reloaded dialogue."""
    assert set(Answer.model_fields) <= set(SessionMessage.model_fields)
    assert set(Answer.model_fields) <= set(AssistantMessage.model_fields) | {"steps"}


async def test_a_rename_changes_the_listed_title_but_not_the_header(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await chat.ask(LOCAL_PRINCIPAL, "s1", "первый вопрос")
        await chat.ask(LOCAL_PRINCIPAL, "s1", "второй вопрос")

    await SessionLog(sessions).append("s1", SessionRenamed(title="про акт"))

    listed = await chat.list_sessions(LOCAL_PRINCIPAL)
    assert [item.title for item in listed] == ["про акт"]
    detail = await chat.read_session(LOCAL_PRINCIPAL, "s1")
    assert detail.session.title == "про акт"

    events = await SessionLog(sessions).read("s1")
    assert isinstance(events[0], SessionStarted)
    assert events[0].title == "первый вопрос", "append-only: the header is never rewritten"


WRITER = Principal(
    subject="token:alice",
    scopes=frozenset({"ask", "ingest", "sessions:read", "sessions:write"}),
    kind="token",
)
OTHER_WRITER = Principal(
    subject="token:bob",
    scopes=frozenset({"ask", "ingest", "sessions:read", "sessions:write"}),
    kind="token",
)


async def test_rename_session_journals_the_name_without_rewriting_the_header(
    tmp_path: Path,
) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await chat.ask(WRITER, "s1", "первый вопрос")
        info = await chat.rename_session(WRITER, "s1", "  Договор аренды  ")

    assert info.title == "Договор аренды"
    assert [item.title for item in await chat.list_sessions(WRITER)] == ["Договор аренды"]
    events = await SessionLog(sessions).read("s1")
    assert isinstance(events[0], SessionStarted)
    assert events[0].title == "первый вопрос"
    assert any(isinstance(event, SessionRenamed) for event in events)


async def test_delete_session_removes_the_dialogue_only_for_its_owner(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await chat.ask(WRITER, "s1", "вопрос")

        with pytest.raises(SessionNotFound):
            await chat.delete_session(OTHER_WRITER, "s1")
        assert [item.session_id for item in await chat.list_sessions(WRITER)] == ["s1"]

        await chat.delete_session(WRITER, "s1")

    assert await chat.list_sessions(LOCAL_PRINCIPAL) == ()
    with pytest.raises(SessionNotFound):
        await chat.delete_session(WRITER, "s1")


async def test_renaming_a_foreign_session_is_a_404(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await chat.ask(WRITER, "s1", "вопрос")

    with pytest.raises(SessionNotFound):
        await chat.rename_session(OTHER_WRITER, "s1", "Чужое")
    assert [item.title for item in await chat.list_sessions(WRITER)] == ["вопрос"]


async def test_renaming_and_deleting_need_the_write_scope(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await chat.ask(ALICE, "s1", "вопрос")

    with pytest.raises(Forbidden, match="sessions:write"):
        await chat.rename_session(ALICE, "s1", "Новое")
    with pytest.raises(Forbidden, match="sessions:write"):
        await chat.delete_session(ALICE, "s1")


async def test_a_blank_or_oversized_title_is_rejected_before_the_journal(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await chat.ask(WRITER, "s1", "вопрос")

    with pytest.raises(ConfigError, match="title"):
        await chat.rename_session(WRITER, "s1", "   ")
    with pytest.raises(ConfigError, match="title"):
        await chat.rename_session(WRITER, "s1", "x" * 81)
    assert [item.title for item in await chat.list_sessions(WRITER)] == ["вопрос"]


async def test_recorded_sequences_are_the_actual_appended_events(tmp_path: Path) -> None:
    registry = _registry(SearchingAnswerer())
    log = MemorySessionStore()
    async with await PipelineService.open(_spec(tmp_path), registry=registry) as pipeline:
        chat = ChatService(pipeline, log)
        pairs: list[tuple[int, int]] = []
        await chat.ask(
            LOCAL_PRINCIPAL, "s1", "same question", on_recorded=lambda q, a: pairs.append((q, a))
        )
        await chat.ask(
            LOCAL_PRINCIPAL, "s1", "same question", on_recorded=lambda q, a: pairs.append((q, a))
        )
        events = await log.read("s1")
        assert len(pairs) == 2
        for q, a in pairs:
            assert isinstance(events[q], UserMessage)
            assert isinstance(events[a], AssistantMessage)
            assert a > q + 1  # tool call/result records intervene
        assert pairs[0] != pairs[1]


@pytest.mark.parametrize("backend", ["memory", "jsonl"])
async def test_concurrent_answers_retain_their_question_identity(
    tmp_path: Path, backend: str
) -> None:
    """Journal order alone cannot associate answers with interleaved questions."""
    import anyio

    class InterleavedAnswerer(FakeAnswerer):
        def __init__(self) -> None:
            super().__init__()
            self.first_started = anyio.Event()
            self.release_first = anyio.Event()

        async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
            if query == "first":
                self.first_started.set()
                await self.release_first.wait()
            return await super().answer(query, hits, opts)

    answerer = InterleavedAnswerer()
    log: SessionStore = (
        MemorySessionStore() if backend == "memory" else SessionLog(tmp_path / "log")
    )
    async with await PipelineService.open(
        _spec(tmp_path), registry=_registry(answerer)
    ) as pipeline:
        chat = ChatService(pipeline, log)
        pairs: dict[str, tuple[int, int]] = {}

        async def ask(query: str) -> None:
            await chat.ask(
                LOCAL_PRINCIPAL,
                "s1",
                query,
                on_recorded=lambda q, a: pairs.update({query: (q, a)}),
            )

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(ask, "first")
            await answerer.first_started.wait()
            await ask("second")
            answerer.release_first.set()

        detail = await chat.read_session(LOCAL_PRINCIPAL, "s1")
        messages = {message.seq: message for message in detail.messages}
        assert pairs["first"][0] < pairs["second"][0] < pairs["second"][1] < pairs["first"][1]
        for query, (question_seq, answer_seq) in pairs.items():
            assert messages[question_seq].text == query
            assert messages[answer_seq].attrs["ocrrag.question_seq"] == str(question_seq)
            assert messages[answer_seq].question_seq == question_seq


@pytest.mark.parametrize("value", ["", "0", "-1", "abc", "١", "9" * 5000, "10"])
def test_question_link_ignores_invalid_or_future_journal_metadata(value: str) -> None:
    from ocrrag_services.session_views import to_message

    event = AssistantMessage(seq=10, text="answer", attrs={"ocrrag.question_seq": value})
    assert to_message(event).question_seq is None


def test_old_journal_answer_without_question_link_still_reads() -> None:
    from ocrrag_services.session_views import to_message

    event = AssistantMessage(seq=2, text="old answer")
    assert to_message(event).question_seq is None


async def test_the_answer_frame_carries_named_citations(tmp_path: Path) -> None:
    """The stream's last frame is the answer, so it leaves the service already named.

    The pipeline emits its final event before the services layer could annotate anything;
    a client printing the frame as it arrived showed every source as «документ больше
    недоступен» — the state reserved for a document that is really gone.
    """
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором.", encoding="utf-8")
    events: list[object] = []
    async with await PipelineService.open(
        _spec(tmp_path), registry=_registry(RecordingAnswerer())
    ) as pipeline:
        await pipeline.ingest_paths(LOCAL_PRINCIPAL, [document])
        answer = await pipeline.ask(LOCAL_PRINCIPAL, "кто подписал акт", progress=events.append)

    frames = [event for event in events if isinstance(event, AnswerCompleted)]

    assert len(frames) == 1
    assert [citation.document_title for citation in frames[0].answer.citations] == ["act.txt"]
    assert [citation.page_count for citation in frames[0].answer.citations] == [1]
    # The returned answer is the same object the frame carried, not a second naming.
    assert frames[0].answer == answer


async def test_a_recorded_answer_is_named_when_it_is_read(tmp_path: Path) -> None:
    """A dialogue written before citations carried a name is still openable.

    The journal stores what the answer was built from, not the name of the document: an old
    record carries `document_title=""`, and the screen reads that as «the document is gone».
    Naming on read fixes the record; a document that is really gone keeps the empty name.
    """
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором.", encoding="utf-8")
    sessions = tmp_path / "sessions"
    registry = _registry(FakeAnswerer())
    async with await PipelineService.open(_spec(tmp_path), registry=registry) as pipeline:
        report = (await pipeline.ingest_paths(LOCAL_PRINCIPAL, [document]))[0]

    log = SessionLog(sessions)
    await log.start(
        "old",
        namespace="test",
        pipeline_hash="hash",
        model="fake",
        attrs={},
    )
    await log.append("old", UserMessage(text="кто подписал акт"))
    await log.append(
        "old",
        AssistantMessage(
            text="Директор.",
            citations=(
                Citation(
                    document_id=report.document_id,
                    chunk_id="chunk-1",
                    page_from=0,
                    page_to=0,
                    snippet="Акт подписан директором.",
                    source="upload:act.txt",
                ),
                Citation(
                    document_id="deleted-document",
                    chunk_id="chunk-9",
                    page_from=0,
                    page_to=0,
                    snippet="Удалённый документ.",
                    source="upload:gone.txt",
                ),
            ),
        ),
    )

    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=registry
    ) as chat:
        detail = await chat.read_session(LOCAL_PRINCIPAL, "old")

    citations = detail.messages[1].citations
    assert [(item.document_title, item.page_count) for item in citations] == [
        ("act.txt", 1),
        ("", 0),
    ]


class _FailingAnswerer(FakeAnswerer):
    """A model that accepts the turn and then breaks."""

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        raise TransientError("model is unavailable")


class _BlockingAnswerer(FakeAnswerer):
    """A model that never finishes, so a stop lands in the middle of the turn."""

    def __init__(self) -> None:
        super().__init__()
        self.started = anyio.Event()

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        self.started.set()
        await anyio.sleep_forever()


async def test_a_failed_turn_is_closed_with_the_code_that_ended_it(tmp_path: Path) -> None:
    """The journal is append-only: a turn with no answer still needs a terminal record."""
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(_FailingAnswerer())
    ) as chat:
        with pytest.raises(TransientError):
            await chat.ask(LOCAL_PRINCIPAL, "s1", "кто подписал акт")

        detail = await chat.read_session(LOCAL_PRINCIPAL, "s1")

    assert [message.role for message in detail.messages] == ["user", "assistant"]
    closed = detail.messages[1]
    assert closed.text == ""
    assert closed.attrs["error"] == "TransientError"
    # The link is what lets a screen offer the same question again, not another one.
    assert closed.question_seq == detail.messages[0].seq


async def test_a_stopped_turn_is_closed_by_the_journal(tmp_path: Path) -> None:
    """A reader who stops a turn leaves a closed turn, not a question that waits forever."""
    sessions = tmp_path / "sessions"
    answerer = _BlockingAnswerer()
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(answerer)
    ) as chat:
        with anyio.move_on_after(5):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(chat.ask, LOCAL_PRINCIPAL, "s1", "кто подписал акт")
                await answerer.started.wait()
                tasks.cancel_scope.cancel()

        events = await SessionLog(sessions).read("s1")

    assert [event.type for event in events] == ["session", "user", "assistant"]
    assert events[-1].attrs["error"] == "Cancelled"
    assert events[-1].attrs["ocrrag.question_seq"] == "1"


async def test_the_preflight_does_not_create_a_dialogue(tmp_path: Path) -> None:
    """Only a turn opens a dialogue: an aborted request must not leave an empty one."""
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await chat.check_session(LOCAL_PRINCIPAL, "fresh")

        assert await chat.list_sessions(LOCAL_PRINCIPAL) == ()

    assert not (sessions / "fresh.jsonl").exists()


async def test_the_preflight_refuses_a_foreign_session_without_writing(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    reader = Principal(subject="token:reader", scopes=frozenset({"sessions:read"}), kind="token")
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await chat.ask(ALICE, "s1", "вопрос")

        with pytest.raises(SessionNotFound):
            await chat.check_session(BOB, "s1")
        with pytest.raises(Forbidden, match="ask"):
            await chat.check_session(reader, "s1")

        assert len(await SessionLog(sessions).read("s1")) == 3
