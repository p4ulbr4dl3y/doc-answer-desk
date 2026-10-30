"""Chat use case: journaling, history hand-off and session identity."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest
from ocrrag_core import (
    Answer,
    AnswerOptions,
    ConfigError,
    Hit,
    Registry,
    StoreFilter,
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
    ChatService,
    Forbidden,
    PipelineService,
    Principal,
    SessionNotFound,
    list_sessions,
)
from ocrrag_session_jsonl import SessionError, SessionLog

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

    listed = await list_sessions(LOCAL_PRINCIPAL, sessions)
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

    assert [item.session_id for item in await list_sessions(LOCAL_PRINCIPAL, sessions)] == ["s1"]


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

    assert await list_sessions(LOCAL_PRINCIPAL, sessions) == ()


async def test_an_oversized_filter_does_not_create_a_session(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    flt = StoreFilter(document_ids=tuple(f"doc-{number}" for number in range(201)))
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(RecordingAnswerer())
    ) as chat:
        with pytest.raises(ConfigError, match="at most 200 document ids"):
            await chat.ask(LOCAL_PRINCIPAL, "s1", "акт", flt=flt)

    assert await list_sessions(LOCAL_PRINCIPAL, sessions) == ()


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

    assert [item.session_id for item in await list_sessions(ALICE, sessions)] == ["s1"]
    assert await list_sessions(BOB, sessions) == ()
    # The local principal owns the node: the CLI keeps listing everything.
    assert [item.session_id for item in await list_sessions(LOCAL_PRINCIPAL, sessions)] == ["s1"]


async def test_a_journal_without_an_owner_stays_local(tmp_path: Path) -> None:
    """Files written before ADR-0021 have no subject: the CLI reads them, tokens do not."""
    sessions = tmp_path / "sessions"
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        await SessionLog(sessions).start("legacy", namespace=chat.namespace, pipeline_hash="h")

        with pytest.raises(SessionNotFound):
            await chat.ask(ALICE, "legacy", "вопрос")

    assert [item.session_id for item in await list_sessions(LOCAL_PRINCIPAL, sessions)] == [
        "legacy"
    ]


async def test_a_missing_scope_fails_before_writing(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    reader = Principal(subject="token:reader", scopes=frozenset({"sessions:read"}), kind="token")
    async with await ChatService.open(
        _spec(tmp_path), sessions_root=sessions, registry=_registry(FakeAnswerer())
    ) as chat:
        with pytest.raises(Forbidden, match="ask"):
            await chat.ask(reader, "s1", "вопрос")

    assert await list_sessions(LOCAL_PRINCIPAL, sessions) == ()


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
