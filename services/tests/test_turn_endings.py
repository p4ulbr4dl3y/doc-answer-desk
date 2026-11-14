"""A turn has one ending, however many processes try to write it (F-28).

`settle_turn` is reached by paths that do not see each other: the worker whose answer
failed, a restarted process closing what the previous one owed, and — on a shared
queue — the sweeper of every replica. It used to read the journal, decide, and append as
three steps, so two closers both found the turn open and the dialogue got two endings.
"""

from __future__ import annotations

from pathlib import Path

import anyio
from ocrrag_services.turn_endings import QUESTION_SEQ, settle_turn, turn_settled
from ocrrag_session_jsonl import AssistantMessage, SessionLog, UserMessage

CLOSERS = 20


async def _dialogue(tmp_path: Path) -> tuple[SessionLog, int]:
    log = SessionLog(tmp_path)
    await log.start("s", namespace="ns", pipeline_hash="h")
    question = await log.append("s", UserMessage(text="что в акте?"))
    return log, question.seq


async def test_concurrent_closers_write_one_ending(tmp_path: Path) -> None:
    log, question_seq = await _dialogue(tmp_path)
    wrote: list[bool] = []

    async def close(code: str) -> None:
        wrote.append(await settle_turn(log, "s", question_seq, code))

    async with anyio.create_task_group() as tasks:
        for index in range(CLOSERS):
            tasks.start_soon(close, "Interrupted" if index % 2 else "Cancelled")

    assert wrote.count(True) == 1, "exactly one caller is told it wrote the ending"
    endings = [event for event in await log.read("s") if isinstance(event, AssistantMessage)]
    assert len(endings) == 1
    assert endings[0].attrs[QUESTION_SEQ] == str(question_seq)
    assert endings[0].attrs["error"] in {"Interrupted", "Cancelled"}


async def test_an_answered_turn_is_not_closed_again(tmp_path: Path) -> None:
    log, question_seq = await _dialogue(tmp_path)
    await log.append(
        "s", AssistantMessage(text="Акт подписан.", attrs={QUESTION_SEQ: str(question_seq)})
    )

    assert await settle_turn(log, "s", question_seq, "Interrupted") is False
    assert await turn_settled(log, "s", question_seq)
    endings = [event for event in await log.read("s") if isinstance(event, AssistantMessage)]
    assert [event.text for event in endings] == ["Акт подписан."]


async def test_the_next_turn_is_closed_on_its_own(tmp_path: Path) -> None:
    log, first = await _dialogue(tmp_path)
    assert await settle_turn(log, "s", first, "Cancelled") is True
    second = (await log.append("s", UserMessage(text="а кем?"))).seq

    assert await settle_turn(log, "s", second, "Interrupted") is True
    assert await settle_turn(log, "s", second, "Interrupted") is False


async def test_a_missing_dialogue_is_a_quiet_no(tmp_path: Path) -> None:
    # Best effort: the caller is already failing, and its own error is the report.
    assert await settle_turn(SessionLog(tmp_path), "gone", 1, "Interrupted") is False
