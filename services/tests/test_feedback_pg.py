"""Feedback persists in the same database and is removed by the session FK."""

from __future__ import annotations

import os
import uuid
from contextlib import suppress

import psycopg
import pytest
from ocrrag_core import ConfigError
from ocrrag_services import Forbidden, Principal, SessionNotFound
from ocrrag_services.feedback import FeedbackRequest
from ocrrag_services.feedback_pg import PgFeedbackStore
from ocrrag_session_jsonl import AssistantMessage, UserMessage
from ocrrag_session_pg import PgSessionLog

pytestmark = [pytest.mark.integration, pytest.mark.postgres]
DSN = os.environ.get(
    "OCRAG_SESSION_PG_DSN", "postgresql://ocrrag_state:ocrrag@127.0.0.1:55432/ocrrag"
)


@pytest.fixture
async def store():
    try:
        with psycopg.connect(DSN, connect_timeout=2):
            pass
    except psycopg.Error:
        if os.environ.get("OCRAG_SESSION_PG_DSN") or os.environ.get("CI"):
            raise
        pytest.skip("Postgres is not configured")
    log = PgSessionLog(DSN)
    sid = "feedbacktest-" + uuid.uuid4().hex
    try:
        yield log, PgFeedbackStore(log), sid
    finally:
        with suppress(SessionNotFound):
            await log.delete(sid)
        await log.aclose()


async def test_feedback_is_scoped_to_one_turn_and_cascades_on_delete(store) -> None:
    log, feedback, sid = store
    owner = Principal(subject="alice", kind="token", scopes=frozenset({"ask"}))
    other = Principal(subject="bob", kind="token", scopes=frozenset({"ask"}))
    reviewer = Principal(subject="reviewer", kind="token", scopes=frozenset({"feedback:read"}))
    started = await log.start(sid, namespace="ns", pipeline_hash="p", attrs={"subject": "alice"})
    question = await log.append(sid, UserMessage(text="question"))
    await log.append(sid, UserMessage(text="unshared private text"))
    answer = await log.append(
        sid, AssistantMessage(text="answer", attrs={"ocrrag.question_seq": str(question.seq)})
    )
    request = FeedbackRequest(
        session_started_at=started.ts,
        rating="problem",
        reason="answer",
        comment="wrong",
        consent=True,
    )
    with pytest.raises(SessionNotFound):
        await feedback.submit(other, sid, answer.seq, request)
    with pytest.raises(Forbidden):
        await feedback.list(owner)
    with pytest.raises(ConfigError):
        await feedback.submit(owner, sid, question.seq, request)
    saved = await feedback.submit(owner, sid, answer.seq, request)
    assert saved.context.question == "question"
    assert "unshared private text" not in saved.model_dump_json()
    changed = await feedback.submit(
        owner,
        sid,
        answer.seq,
        FeedbackRequest(session_started_at=started.ts, rating="helpful", consent=True),
    )
    assert changed.id == saved.id
    page = await feedback.list(reviewer, limit=100)
    assert sum(item.id == saved.id for item in page.items) == 1
    assert next(item for item in page.items if item.id == saved.id).rating == "helpful"
    await log.delete(sid)
    page = await feedback.list(reviewer, limit=100)
    assert all(item.id != saved.id for item in page.items)
    with pytest.raises(SessionNotFound):
        await feedback.submit(owner, sid, answer.seq, request)


async def test_submit_delete_race_cannot_leave_an_orphan(store) -> None:
    import anyio

    log, feedback, sid = store
    owner = Principal(subject="alice", kind="token", scopes=frozenset({"ask"}))
    reviewer = Principal(subject="reviewer", kind="token", scopes=frozenset({"feedback:read"}))
    started = await log.start(sid, namespace="ns", pipeline_hash="p", attrs={"subject": "alice"})
    question = await log.append(sid, UserMessage(text="q"))
    answer = await log.append(
        sid, AssistantMessage(text="a", attrs={"ocrrag.question_seq": str(question.seq)})
    )
    request = FeedbackRequest(session_started_at=started.ts, rating="helpful", consent=True)
    # Prime DDL before racing the operations; the database lock serializes the two writes.
    await feedback.list(reviewer)

    async def submit() -> None:
        with suppress(SessionNotFound):
            await feedback.submit(owner, sid, answer.seq, request)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(submit)
        tasks.start_soon(log.delete, sid)

    assert all(item.context.session_id != sid for item in (await feedback.list(reviewer)).items)
    # Even a recreated session with the same id and owner cannot accept a stale submission.
    await log.start(sid, namespace="ns", pipeline_hash="p", attrs={"subject": "alice"})
    new_question = await log.append(sid, UserMessage(text="new question"))
    new_answer = await log.append(
        sid,
        AssistantMessage(text="new answer", attrs={"ocrrag.question_seq": str(new_question.seq)}),
    )
    with pytest.raises(SessionNotFound):
        await feedback.submit(owner, sid, new_answer.seq, request)


@pytest.mark.parametrize("fail", [False, True])
async def test_rewrite_turn_feedback_round_trip(store, tmp_path, fail: bool) -> None:
    """Exercise the real rewrite plugin, journal, submission and reviewer projection."""
    import json

    import httpx
    from ocrrag_core import Answer, AnswerOptions, Hit, Registry
    from ocrrag_core.testing import FakeAnswerer, FakeChunker, FakeEmbedder, FakeOcr, FakeStore
    from ocrrag_plugin_answerer_rewrite import RewriteAnswerer
    from ocrrag_services import ChatService, PipelineService

    class RefusingAnswerer(FakeAnswerer):
        async def answer(self, query: str, hits: list[Hit], opts: AnswerOptions) -> Answer:
            return Answer(text="first refusal private", refused=True)

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        system = payload["messages"][0]["content"]
        rewrite = "поисковые запросы" in system
        calls.append("rewrite" if rewrite else "answer")
        if fail and not rewrite:
            return httpx.Response(500, json={"error": "private failure"})
        text = "штраф сумма" if rewrite else "Ответ: 500 рублей"
        return httpx.Response(
            200, json={"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
        )

    log, feedback, sid = store
    owner = Principal(subject="alice", kind="token", scopes=frozenset({"ask", "ingest"}))
    reviewer = Principal(subject="reviewer", kind="token", scopes=frozenset({"feedback:read"}))
    registry = Registry()
    for port, plugin in (
        ("ocr", FakeOcr()),
        ("chunker", FakeChunker()),
        ("embedder", FakeEmbedder()),
        ("store", FakeStore()),
        ("answerer", RefusingAnswerer()),
    ):
        registry.register_instance(port, plugin)
    registry.register(
        "answerer", "rewrite", lambda: RewriteAnswerer(transport=httpx.MockTransport(handler))
    )
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(
        """version: "2"
corpus: test
corpus_version: v1
stages:
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake, escalate_to: rewrite}
  - port: answerer
    plugin: rewrite
    id: rewrite
    config: {base_url: "http://test", model: m, retry_attempts: 0}
""",
        encoding="utf-8",
    )
    doc = tmp_path / "doc.txt"
    doc.write_text("Штраф составляет 500 рублей.", encoding="utf-8")
    async with await PipelineService.open(spec, registry=registry) as pipeline:
        await pipeline.ingest_paths(owner, [doc])
        chat = ChatService(pipeline, log)
        ids: list[tuple[int, int]] = []
        answer = await chat.ask(
            owner, sid, "Какой штраф?", escalate=True, on_recorded=lambda q, a: ids.append((q, a))
        )
        events = await log.read(sid)
        request = FeedbackRequest(session_started_at=events[0].ts, rating="helpful", consent=True)
        record = await feedback.submit(owner, sid, ids[0][1], request)
        reviewed = next(
            item for item in (await feedback.list(reviewer)).items if item.id == record.id
        )
        assert reviewed.context.question == "Какой штраф?"
        assert reviewed.context.question_seq == ids[0][0]
        assert reviewed.context.answer == answer.text
        assert reviewed.context.citations == answer.citations
        assert reviewed.context.refused == answer.refused
        assert reviewed.context.escalation_outcome == ("failed" if fail else "answered")
        assert "rewrite" in calls
        assert "answer" in calls
        if fail:
            assert answer.text == "first refusal private"
        else:
            assert answer.text != "first refusal private"
            assert "first refusal private" not in reviewed.model_dump_json()
        assert "private failure" not in reviewed.model_dump_json()
