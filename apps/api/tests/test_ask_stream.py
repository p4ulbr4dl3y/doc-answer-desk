"""`POST /ask/stream` refusals happen before the stream, and failures end it in-band."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import anyio
import pytest
from litestar.testing import TestClient
from ocrrag_api import AuthSettings, create_app
from ocrrag_api.routes.ask import _follow
from ocrrag_api.routes.common import _stream_turn
from ocrrag_core import (
    AnswerCompleted,
    AnswerDelta,
    HitsFound,
    Registry,
    StepStarted,
    TransientError,
)
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_services import LOCAL_PRINCIPAL, TurnReplay

SPEC = """
version: "2"
corpus: stream
corpus_version: v1
options:
  chunk: {min_tokens: 1}
stages:
  - {port: connector, plugin: fake}
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""

DOCS = {"act.txt": "Акт подписан директором Ивановым.".encode()}
ALICE = "alice-token"
BOB = "bob-token"
SSE_SEPARATOR = "\n\n"


class _FailingAnswerer(FakeAnswerer):
    """A model that accepts the turn and then fails, after the response has started."""

    async def answer(self, query: str, hits, opts) -> object:  # type: ignore[no-untyped-def]
        raise TransientError("model is unavailable")


def _registry(answerer: FakeAnswerer | None = None) -> Registry:
    registry = Registry()
    registry.register_instance("connector", FakeConnector(DOCS))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", answerer or FakeAnswerer())
    return registry


def _client(
    tmp_path: Path,
    *,
    answerer: FakeAnswerer | None = None,
    auth: AuthSettings | None = None,
) -> TestClient:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    return TestClient(
        create_app(
            spec_path=spec,
            sessions_root=tmp_path / "sessions",
            uploads_root=tmp_path / "uploads",
            jobs_root=tmp_path / "jobs",
            registry=_registry(answerer),
            auth=auth,
        )
    )


def _token_client(tmp_path: Path) -> TestClient:
    tokens = tmp_path / "tokens.txt"
    tokens.write_text(f"{ALICE}\n{BOB}\n", encoding="utf-8")
    return _client(
        tmp_path,
        auth=AuthSettings(mode="token", tokens_file=tokens, scopes=("ask",)),
    )


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _sse_frames(body: bytes) -> list[tuple[str, dict]]:
    text = body.decode("utf-8").replace("\r\n", "\n")
    frames: list[tuple[str, dict]] = []
    for block in text.split(SSE_SEPARATOR):
        if not block.strip():
            continue
        event = ""
        data = ""
        for line in block.split("\n"):
            name, _, value = line.partition(":")
            if name == "event":
                event = value.strip()
            elif name == "data":
                data = value.strip()
        frames.append((event, json.loads(data)))
    return frames


def _journal(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_a_blank_query_is_400_before_the_stream(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/ask/stream", json={"query": "   "})

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["error"]["code"] == "ConfigError"
    assert not (tmp_path / "sessions" / "s1.jsonl").exists()


def test_stopping_a_dialogue_nothing_is_waiting_for_is_not_an_error(tmp_path: Path) -> None:
    """A turn that already ended is left alone: the state it reached is the truth."""
    with _client(tmp_path) as client:
        client.post("/ask/stream", json={"query": "кто подписал", "session": "s1"})
        stopped = client.post("/ask/stop", json={"session": "s1"})
        attached = client.get("/ask/stream", params={"session": "s1"})

    assert stopped.status_code == 202
    assert stopped.json() == {"cancelled": False}
    # Nothing is in flight, so there is nothing to join: the journal is the answer.
    assert attached.status_code == 404
    assert attached.json()["error"]["code"] == "NotFound"


@pytest.mark.anyio
async def test_a_buffered_question_waits_for_the_turn_in_flight() -> None:
    """One dialogue, one answer: the transport does not change the rule.

    `POST /ask` waits for its answer instead of queueing, but the dialogue it writes to
    may already be thinking. Two answers interleaved in one journal is the defect, and a
    second transport is not a licence for it.
    """
    from ocrrag_api.ask_schemas import AskRequest
    from ocrrag_api.routes.ask import ask
    from ocrrag_services.jobs import TurnRunning

    asked: list[str] = []

    async def check_session(principal: object, session: str) -> None:
        return None

    async def turn_for_session(principal: object, session: str) -> object:
        return SimpleNamespace(id="job-1")

    @asynccontextmanager
    async def inline_turn(principal: object, session: str) -> AsyncIterator[None]:
        # The registry's claim: it refuses when the dialogue is already thinking.
        if await turn_for_session(principal, session) is not None:
            raise TurnRunning(f"session {session!r} already has a turn in flight")
        yield

    async def no_answer(*args: object, **kwargs: object) -> object:
        asked.append(str(args[1]))
        raise AssertionError("the second question was asked")

    state = SimpleNamespace(
        jobs=SimpleNamespace(turn_for_session=turn_for_session, inline_turn=inline_turn),
        chat=SimpleNamespace(check_session=check_session, ask=no_answer),
    )

    with pytest.raises(TurnRunning):
        await ask.fn(AskRequest(query="а когда", session="s1"), LOCAL_PRINCIPAL, state)  # type: ignore[arg-type]

    assert asked == []


def test_a_foreign_dialogue_cannot_be_stopped_or_watched(tmp_path: Path) -> None:
    """A stranger sees no turn and cannot stop one: `false` and 404, never a 403 oracle."""
    with _token_client(tmp_path) as client:
        own = client.post(
            "/ask/stream",
            json={"query": "кто подписал", "session": "s1"},
            headers=_bearer(ALICE),
        )
        stopped = client.post("/ask/stop", json={"session": "s1"}, headers=_bearer(BOB))
        attached = client.get("/ask/stream", params={"session": "s1"}, headers=_bearer(BOB))

    assert own.status_code == 200
    assert stopped.status_code == 202
    assert stopped.json() == {"cancelled": False}
    assert attached.status_code == 404
    assert attached.json()["error"]["code"] == "NotFound"
    assert "alice" not in stopped.text


def test_a_foreign_session_is_404_before_the_stream(tmp_path: Path) -> None:
    with _token_client(tmp_path) as client:
        own = client.post(
            "/ask/stream",
            json={"query": "кто подписал", "session": "s1"},
            headers=_bearer(ALICE),
        )
        foreign = client.post(
            "/ask/stream",
            json={"query": "а когда?", "session": "s1"},
            headers=_bearer(BOB),
        )

    assert own.status_code == 200
    assert own.headers["content-type"].startswith("text/event-stream")
    assert foreign.status_code == 404
    assert foreign.headers["content-type"].startswith("application/json")
    assert foreign.json()["error"]["code"] == "NotFound"
    assert (tmp_path / "sessions" / "s1.jsonl").exists(), "the owner's dialogue survives"


def test_a_session_from_another_namespace_is_400_before_the_stream(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    (sessions / "s1.jsonl").write_text(
        json.dumps(
            {
                "type": "session",
                "v": 2,
                "seq": 0,
                "ts": "2026-01-01T00:00:00+00:00",
                "version": 2,
                "session_id": "s1",
                "namespace": "another-index",
                "pipeline_hash": "deadbeef",
                "model": "",
                "title": "",
                "attrs": {"subject": "local"},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    with _client(tmp_path) as client:
        response = client.post("/ask/stream", json={"query": "вопрос", "session": "s1"})

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["error"]["code"] == "ConfigError"


def test_an_answerer_failure_ends_the_stream_with_an_error_and_closes_the_turn(
    tmp_path: Path,
) -> None:
    with (
        _client(tmp_path, answerer=_FailingAnswerer()) as client,
        client.stream(
            "POST", "/ask/stream", json={"query": "кто подписал", "session": "s1"}
        ) as response,
    ):
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        frames = _sse_frames(response.read())

    assert frames == [("error", {"code": "TransientError", "message": "model is unavailable"})]
    assert not any(name == "answer" for name, _ in frames)

    events = _journal(tmp_path / "sessions" / "s1.jsonl")
    assert [event["type"] for event in events] == ["session", "user", "assistant"]
    assert events[-1]["attrs"]["error"] == "TransientError"
    assert "message" not in events[-1]["attrs"]


def test_stream_identity_is_the_recorded_message(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        response = client.post("/ask/stream", json={"query": "same question", "session": "s1"})
    assert response.status_code == 200
    answer = next(payload for event, payload in _sse_frames(response.content) if event == "answer")
    events = _journal(tmp_path / "sessions" / "s1.jsonl")
    assert any(e["seq"] == answer["question_seq"] and e["type"] == "user" for e in events)
    assert any(e["seq"] == answer["message_seq"] and e["type"] == "assistant" for e in events)


def test_repeated_questions_have_distinct_persisted_answer_ids(tmp_path: Path) -> None:
    """A future review must address a turn, not the text shared by two questions."""
    with _client(tmp_path) as client:
        first = client.post("/v1/ask/stream", json={"query": "same question", "session": "s1"})
        second = client.post("/v1/ask/stream", json={"query": "same question", "session": "s1"})
        assert first.status_code == second.status_code == 200
        first_answer = next(p for event, p in _sse_frames(first.content) if event == "answer")
        second_answer = next(p for event, p in _sse_frames(second.content) if event == "answer")
        history = client.get("/v1/sessions/s1")
        assert history.status_code == 200

    assert first_answer["session"] == second_answer["session"] == "s1"
    assert first_answer["message_seq"] != second_answer["message_seq"]
    assert first_answer["question_seq"] != second_answer["question_seq"]
    messages = {message["seq"]: message for message in history.json()["messages"]}
    for answer in (first_answer, second_answer):
        assert messages[answer["question_seq"]]["role"] == "user"
        assert messages[answer["question_seq"]]["text"] == "same question"
        assert messages[answer["message_seq"]]["role"] == "assistant"
        assert messages[answer["message_seq"]]["text"] == answer["answer"]["text"]
        assert messages[answer["message_seq"]]["attrs"]["ocrrag.question_seq"] == str(
            answer["question_seq"]
        )
        assert messages[answer["message_seq"]]["question_seq"] == answer["question_seq"]


def test_stream_and_non_stream_share_persisted_turn_identity(tmp_path: Path) -> None:
    """Both delivery modes must identify the stored answer in the same session."""
    with _client(tmp_path) as client:
        regular = client.post("/v1/ask", json={"query": "first", "session": "s1"})
        streamed = client.post("/v1/ask/stream", json={"query": "second", "session": "s1"})
        assert regular.status_code == streamed.status_code == 200
        regular_answer = regular.json()
        stream_answer = next(p for event, p in _sse_frames(streamed.content) if event == "answer")
        history = client.get("/v1/sessions/s1")
        assert history.status_code == 200

    messages = {message["seq"]: message for message in history.json()["messages"]}
    assert regular_answer["message_seq"] != stream_answer["message_seq"]
    for answer, query in ((regular_answer, "first"), (stream_answer, "second")):
        assert answer["session"] == "s1"
        assert messages[answer["question_seq"]]["text"] == query
        assert messages[answer["message_seq"]]["role"] == "assistant"
        assert messages[answer["message_seq"]]["text"] == answer["answer"]["text"]
        assert messages[answer["message_seq"]]["attrs"]["ocrrag.question_seq"] == str(
            answer["question_seq"]
        )
        assert messages[answer["message_seq"]]["question_seq"] == answer["question_seq"]


def test_stream_failure_log_contains_only_hashed_request_id(tmp_path: Path) -> None:
    import hashlib
    import logging
    from unittest.mock import patch

    request_id = "0123456789abcdef"
    with _client(tmp_path, answerer=_FailingAnswerer()) as client:
        logger = logging.getLogger("ocrrag.api.failures")
        with patch.object(logger, "warning") as warning:
            response = client.post(
                "/v1/ask/stream",
                headers={"X-Request-ID": request_id},
                json={"query": "private question", "session": "private-session"},
            )
    assert response.status_code == 200
    warning.assert_called_once_with(
        "stream_failure request_hash=%s", hashlib.sha256(request_id.encode()).hexdigest()[:16]
    )


def _wait_for_job(client: TestClient, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    status: dict = {}
    while time.monotonic() < deadline:
        status = client.get(f"/jobs/{job_id}").json()
        if status["state"] in {"done", "partial", "failed", "cancelled"}:
            return status
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} did not finish: {status}")


def test_the_answer_frame_names_its_sources(tmp_path: Path) -> None:
    """The last frame is what the screen prints, so it carries the names, not empty strings.

    A frame whose citations arrived unnamed made every source read «документ больше
    недоступен» on a live turn, and the journal only named them on the next read.
    """
    with _client(tmp_path) as client:
        upload = client.post(
            "/documents",
            files={"file": ("act.txt", DOCS["act.txt"], "text/plain")},
        )
        assert upload.status_code == 202, upload.text
        assert _wait_for_job(client, upload.json()["job_id"])["state"] == "done"
        response = client.post("/v1/ask/stream", json={"query": "кто подписал акт"})
        assert response.status_code == 200
        frames = _sse_frames(response.content)

    answer = next(payload for event, payload in frames if event == "answer")
    citations = answer["answer"]["citations"]
    assert citations, answer
    assert {citation["document_title"] for citation in citations} == {"act.txt"}
    assert {citation["page_count"] for citation in citations} == {1}


class _WatchJobs:
    """The registry as `_follow` uses it: the live edge, and the job behind it."""

    def __init__(self, watch: object, job: object) -> None:
        self._watch = watch
        self._job = job

    def watch(self, job_id: str) -> object:
        return self._watch

    async def get(self, job_id: str) -> object:
        return self._job


def _chat(ending: object, replay: object | None = None) -> SimpleNamespace:
    """The chat use case as `_follow` uses it: the journal's ending and its replay."""

    async def replay_turn(
        principal: object, session: str, question_seq: int, after: int = 0
    ) -> object:
        return TurnReplay() if replay is None else replay

    return SimpleNamespace(last_ending=_ending(ending), replay_turn=replay_turn)


def _seed_turn(sessions: Path, *, steps: bool = True, text: str = "") -> None:
    """A dialogue as the node that ran the turn left it: question, steps, maybe the answer."""
    sessions.mkdir(parents=True, exist_ok=True)
    events: list[dict] = [
        {
            "type": "session",
            "v": 1,
            "seq": 0,
            "version": 2,
            "session_id": "s1",
            "namespace": "stream",
            "pipeline_hash": "beef",
            "attrs": {"subject": "local"},
        },
        {"type": "user", "v": 1, "seq": 1, "text": "кто подписал акт"},
    ]
    if steps:
        events.append(
            {
                "type": "tool_call",
                "v": 1,
                "seq": 2,
                "call_id": "step-1",
                "name": "retrieve",
                "arguments": json.dumps({"query": "акт", "step": 1}, ensure_ascii=False),
            }
        )
        events.append(
            {
                "type": "tool_result",
                "v": 1,
                "seq": 3,
                "call_id": "step-1",
                "hits": [{"chunk_id": "c1", "document_id": "doc-1"}],
            }
        )
    if text:
        events.append(
            {
                "type": "assistant",
                "v": 1,
                "seq": len(events),
                "text": text,
                "attrs": {"ocrrag.question_seq": "1"},
            }
        )
    (sessions / "s1.jsonl").write_text(
        "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events), encoding="utf-8"
    )


@pytest.mark.anyio
async def test_a_reloaded_screen_hears_the_steps_it_missed() -> None:
    """Attaching replays the part of the turn the reader was not there for (ADR-0117).

    A reload during an answer finds a turn that has already searched and started writing.
    Without the replay the screen says «Ищу в документах» from zero seconds, which is the
    one thing it can say that is definitely false.
    """
    from ocrrag_services import AssistantMessage
    from ocrrag_services.jobs import TurnWatch

    watch = TurnWatch()
    watch.publish(StepStarted(step=1, kind="retrieve", query="акт"))
    watch.publish(HitsFound(step=1, kind="retrieve", query="акт"))
    watch.publish(AnswerDelta(text="В акте "))
    ending = AssistantMessage(text="В акте подписано.", attrs={"ocrrag.question_seq": "3"})
    # The turn is over: the follower gets what it missed, then the stream ends.
    watch.finish()
    state = SimpleNamespace(
        jobs=_WatchJobs(watch, SimpleNamespace(turn_question_seq=3, state=None, error=None)),
        chat=_chat(ending),
    )

    seen = []
    with anyio.fail_after(5):
        await _follow(state, LOCAL_PRINCIPAL, "s1", "job-1", seen.append)  # type: ignore[arg-type]

    assert [type(event).__name__ for event in seen] == [
        "StepStarted",
        "HitsFound",
        "AnswerDelta",
        "AnswerCompleted",
    ]
    assert seen[2] == AnswerDelta(text="В акте ")
    completed = seen[-1]
    assert isinstance(completed, AnswerCompleted)
    assert completed.answer.text == "В акте подписано."


@pytest.mark.anyio
async def test_a_turn_running_on_another_node_is_followed_through_the_ledger() -> None:
    """No local watch means no live frames, not an endless wait (ADR-0117).

    The turn was admitted here but claimed by a worker elsewhere: this process has no
    watch to read, so the ledger is the only thing that says the turn is over, and the
    journal is the only thing that says what it answered.
    """
    from ocrrag_services import AssistantMessage
    from ocrrag_services.jobs import JobState

    ending = AssistantMessage(text="В акте подписано.", attrs={"ocrrag.question_seq": "3"})
    state = SimpleNamespace(
        jobs=_WatchJobs(
            None, SimpleNamespace(turn_question_seq=3, state=JobState.done, error=None)
        ),
        chat=_chat(ending),
    )

    seen = []
    with anyio.fail_after(5):
        await _follow(state, LOCAL_PRINCIPAL, "s1", "job-1", seen.append)  # type: ignore[arg-type]

    assert [type(event).__name__ for event in seen] == ["AnswerCompleted"]


@pytest.mark.anyio
async def test_a_turn_on_another_node_replays_the_steps_it_already_took(tmp_path: Path) -> None:
    """The node that is not running the turn still shows what the turn did (ADR-0117).

    There is no watch here, so the journal is the only edge the follower shares with the
    worker. Its records are the frames a live follower would have received - the same
    `step` and `hits`, in the same order - and the text comes from the journal too, before
    the frame that ends the stream.
    """
    from ocrrag_services import ChatService
    from ocrrag_services.jobs import JobState

    sessions = tmp_path / "sessions"
    _seed_turn(sessions, text="В акте подписан директор.")
    job = SimpleNamespace(turn_question_seq=1, state=JobState.done, error=None)
    state = SimpleNamespace(
        jobs=_WatchJobs(None, job),
        chat=ChatService.journal(sessions),
    )

    seen = []
    with anyio.fail_after(5):
        await _follow(state, LOCAL_PRINCIPAL, "s1", "job-1", seen.append)  # type: ignore[arg-type]

    assert [type(event).__name__ for event in seen] == [
        "StepStarted",
        "HitsFound",
        "AnswerDelta",
        "AnswerCompleted",
    ], "the order the wire promises: steps, text, answer"
    started, found = seen[0], seen[1]
    assert (started.step, started.kind, started.query) == (1, "retrieve", "акт")
    assert [hit.chunk_id for hit in found.hits] == ["c1"]
    assert seen[2] == AnswerDelta(text="В акте подписан директор.")
    assert seen[3].answer.text == "В акте подписан директор."


@pytest.mark.anyio
async def test_a_turn_on_another_node_reports_its_steps_while_it_runs(tmp_path: Path) -> None:
    """The replay is not a postscript to the answer: it arrives while the turn is running.

    A follower that only hears the ending shows an empty screen for the length of a turn -
    the thing this whole transport was built to stop. The ledger here never leaves
    `running`, so the frames can only come from the journal as it stands.
    """
    from ocrrag_services import ChatService
    from ocrrag_services.jobs import JobState

    sessions = tmp_path / "sessions"
    _seed_turn(sessions)
    job = SimpleNamespace(turn_question_seq=1, state=JobState.running, error=None)
    state = SimpleNamespace(jobs=_WatchJobs(None, job), chat=ChatService.journal(sessions))

    seen: list[object] = []
    with anyio.CancelScope() as scope:

        def sink(event: object) -> None:
            seen.append(event)
            if len(seen) == 2:
                scope.cancel()

        with anyio.fail_after(5):
            await _follow(state, LOCAL_PRINCIPAL, "s1", "job-1", sink)  # type: ignore[arg-type]

    assert [type(event).__name__ for event in seen] == ["StepStarted", "HitsFound"], (
        "a step is reported once, and while the turn is still running"
    )


@pytest.mark.anyio
async def test_a_long_answer_keeps_one_stretch_of_text_across_the_reload() -> None:
    """What a reload replays and what it then follows live is one passage of the answer.

    Cutting the head off the replay instead of the tail leaves the reader with the start of
    the answer, then the current tail, and a hole in the middle - two sentences that were
    never next to each other - until the answer frame silently replaces them.
    """
    from ocrrag_services import AssistantMessage
    from ocrrag_services.jobs import JobState, TurnWatch
    from ocrrag_services.jobs.turns import MAX_REPLAY_CHARS

    watch = TurnWatch()
    written = ""
    for index in range(MAX_REPLAY_CHARS // 10 + 10):
        chunk = f"{index:09d} "
        watch.publish(AnswerDelta(text=chunk))
        written += chunk
    tail = ("и это ", "конец ответа")
    replayed = anyio.Event()
    seen: list[object] = []

    def sink(event: object) -> None:
        seen.append(event)
        if isinstance(event, AnswerDelta):
            replayed.set()

    ending = AssistantMessage(text=written + "".join(tail), attrs={"ocrrag.question_seq": "1"})
    job = SimpleNamespace(turn_question_seq=1, state=JobState.running, error=None)
    state = SimpleNamespace(jobs=_WatchJobs(watch, job), chat=_chat(ending))

    async def follow() -> None:
        await _follow(state, LOCAL_PRINCIPAL, "s1", "job-1", sink)  # type: ignore[arg-type]

    async with anyio.create_task_group() as tg:
        tg.start_soon(follow)
        await replayed.wait()
        for chunk in tail:
            watch.publish(AnswerDelta(text=chunk))
        watch.finish()

    text = "".join(event.text for event in seen if isinstance(event, AnswerDelta))
    assert len(text) == MAX_REPLAY_CHARS + sum(len(chunk) for chunk in tail)
    assert (written + "".join(tail)).endswith(text), "a hole or a duplicate at the seam"
    assert isinstance(seen[-1], AnswerCompleted)


@pytest.mark.anyio
async def test_a_follower_whose_frames_stopped_waits_for_the_ledger() -> None:
    """A slow follower is dropped, and a dropped follower must still hear the ending.

    Its stream closes while the turn is still running here. Ending the response there
    would lose the answer silently; the ledger is what it falls back on.
    """
    from ocrrag_services import AssistantMessage
    from ocrrag_services.jobs import JobState, TurnWatch

    class _SlowJobs(_WatchJobs):
        """A watch that never finishes, over a turn that ends on the second look."""

        def __init__(self, watch: object) -> None:
            super().__init__(watch, None)
            self.looks = 0

        async def get(self, job_id: str) -> object:
            self.looks += 1
            running = SimpleNamespace(turn_question_seq=3, state=None, error=None)
            done = SimpleNamespace(turn_question_seq=3, state=JobState.done, error=None)
            return running if self.looks < 2 else done

    ending = AssistantMessage(text="В акте подписано.", attrs={"ocrrag.question_seq": "3"})
    watch = TurnWatch()
    jobs = _SlowJobs(watch)
    jobs._job = None
    state = SimpleNamespace(
        jobs=jobs,
        chat=_chat(ending),
    )
    # The follower's stream ends the way a dropped one does: the watch filled its buffer
    # and closed it, while the turn it belongs to is still running.
    from ocrrag_services.jobs.turns import WATCH_BUFFER

    assert watch.join()[2] is not None
    for _ in range(WATCH_BUFFER + 1):
        watch.publish(AnswerDelta(text="."))

    seen = []
    with anyio.fail_after(5):
        await _follow(state, LOCAL_PRINCIPAL, "s1", "job-1", seen.append)  # type: ignore[arg-type]

    assert watch.finished is False
    # The frames it did hold are forwarded, and the ending comes from the journal.
    assert {type(event).__name__ for event in seen[:-1]} == {"AnswerDelta"}
    assert isinstance(seen[-1], AnswerCompleted)
    assert seen[-1].answer.text == "В акте подписано."


def _ending(message: object):  # type: ignore[no-untyped-def]
    async def last_ending(principal: object, session: str) -> object:
        return message

    return last_ending


async def test_an_unexpected_crash_ends_the_stream_with_a_frame_not_a_reset(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Only the project's own errors were caught: anything else left through the task
    # group, the body was cut mid-stream and the client saw a reset connection.
    def encode(event: object) -> tuple[str, str]:
        return "delta", json.dumps({"text": getattr(event, "text", "")})

    async def run(sink) -> None:  # type: ignore[no-untyped-def]
        sink(AnswerDelta(text="начало"))
        raise KeyError("postgresql://ocrrag:s3cret@db/ocrrag")

    frames = [frame async for frame in _stream_turn(run, encode)]  # type: ignore[arg-type]

    assert [frame["event"] for frame in frames] == ["delta", "error"]
    closing = json.loads(frames[-1]["data"])
    assert closing["code"] == "InternalError"
    # The cause is for the operator's log, not for whoever is reading the stream.
    assert "s3cret" not in frames[-1]["data"]
    assert "a streamed turn crashed" in caplog.text
