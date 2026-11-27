"""A feedback snapshot is an owned, explicitly identified completed turn."""

from __future__ import annotations

from pathlib import Path

import pytest
from ocrrag_core import ConfigError
from ocrrag_services import ChatService, Forbidden, Principal, SessionNotFound
from ocrrag_session_jsonl import AssistantMessage, SessionLog, UserMessage

OWNER = Principal(subject="owner", kind="token", scopes=frozenset({"ask"}))
OTHER = Principal(subject="other", kind="token", scopes=frozenset({"ask"}))
NO_ASK = Principal(subject="owner", kind="token", scopes=frozenset({"sessions:read"}))


async def test_context_uses_explicit_reference_not_the_nearest_question(tmp_path: Path) -> None:
    log = SessionLog(tmp_path)
    chat = ChatService(None, log)
    await log.start("s1", namespace="ns", pipeline_hash="p", attrs={"subject": "owner"})
    first = await log.append("s1", UserMessage(text="first question"))
    await log.append("s1", UserMessage(text="other private question"))
    answer = await log.append(
        "s1", AssistantMessage(text="answer", attrs={"ocrrag.question_seq": str(first.seq)})
    )

    snapshot = await chat.feedback_context(OWNER, "s1", answer.seq)
    assert snapshot.question_seq == first.seq
    assert snapshot.answer_seq == answer.seq
    assert snapshot.question == "first question"
    assert snapshot.answer == "answer"
    assert "other private question" not in snapshot.model_dump_json()
    with pytest.raises(SessionNotFound):
        await chat.feedback_context(OTHER, "s1", answer.seq)
    with pytest.raises(Forbidden):
        await chat.feedback_context(NO_ASK, "s1", answer.seq)
    await log.delete("s1")
    with pytest.raises(SessionNotFound):
        await chat.feedback_context(OWNER, "s1", answer.seq)


async def test_context_rejects_failed_legacy_or_invalid_turns(tmp_path: Path) -> None:
    log = SessionLog(tmp_path)
    chat = ChatService(None, log)
    await log.start("s1", namespace="ns", pipeline_hash="p", attrs={"subject": "owner"})
    q = await log.append("s1", UserMessage(text="question"))
    old = await log.append("s1", AssistantMessage(text="old answer"))
    failed = await log.append(
        "s1",
        AssistantMessage(
            text="error", attrs={"error": "Failure", "ocrrag.question_seq": str(q.seq)}
        ),
    )
    invalid = await log.append(
        "s1", AssistantMessage(text="answer", attrs={"ocrrag.question_seq": str(old.seq)})
    )
    for seq in (q.seq, old.seq, failed.seq, invalid.seq, 999):
        with pytest.raises(ConfigError):
            await chat.feedback_context(OWNER, "s1", seq)


def test_feedback_requires_consent_and_matching_reason() -> None:
    from ocrrag_services import FeedbackRequest
    from pydantic import ValidationError

    for values in (
        {"rating": "helpful"},
        {"rating": "helpful", "consent": False},
        {"rating": "helpful", "consent": 1},
        {"rating": "problem", "consent": True},
        {"rating": "helpful", "reason": "answer", "consent": True},
        {"rating": "helpful", "comment": "x" * 2001, "consent": True},
    ):
        with pytest.raises(ValidationError):
            FeedbackRequest.model_validate({"session_started_at": "start", **values})


@pytest.mark.parametrize("outcome", ["answered", "refused", "failed"])
async def test_context_shares_only_escalation_outcome(tmp_path: Path, outcome: str) -> None:
    from ocrrag_core import EscalationInfo

    log = SessionLog(tmp_path)
    await log.start("s1", namespace="ns", pipeline_hash="p", attrs={"subject": "owner"})
    q = await log.append("s1", UserMessage(text="question"))
    a = await log.append(
        "s1",
        AssistantMessage(
            text="final",
            attrs={"ocrrag.question_seq": str(q.seq)},
            escalation=EscalationInfo(
                answerer="rewrite",
                outcome=outcome,  # type: ignore[arg-type]
                first_refusal="private first refusal",
                error="private diagnostic",
            ),
        ),
    )
    context = await ChatService(None, log).feedback_context(OWNER, "s1", a.seq)
    assert context.escalation_outcome == outcome
    assert "private" not in context.model_dump_json()


def test_old_feedback_context_without_escalation_remains_readable() -> None:
    from ocrrag_services.feedback import FeedbackContext

    context = FeedbackContext.model_validate(
        {
            "session_id": "s1",
            "question_seq": 1,
            "answer_seq": 2,
            "question": "q",
            "answer": "a",
            "citations": [],
            "refused": False,
            "truncated": False,
        }
    )
    assert context.escalation_outcome is None
