"""One more verdict, asked for the citations the first one omitted.

A model can read the right fragment and still lose its address: the answer is correct, the
marker is a clause number, a document id, or absent. The fragments are already in the
prompt, so repeating the verdict with the `citations` field required is cheaper than
escalating a correct answer - and safe, because the reply is resolved against the same
`seen` chunks the model was shown.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from ocrrag_lib_answer import strip_tool_markup
from ocrrag_lib_llm import ChatClient

from ._chat import _Stats
from .verdict import KuznitsaVerdict, parse_kuznitsa_verdict

log = logging.getLogger(__name__)

REPAIR_INSTRUCTION = (
    "В ответе нет проверяемых ссылок на фрагменты. Повтори тот же вердикт и заполни "
    "`citations` точными `chunk_id` из заголовков показанных фрагментов. Текст ответа не "
    "меняй и id не придумывай."
)


FOLLOWUP_CLARIFY_INSTRUCTION = (
    "Сотрудник уже ответил на уточняющий вопрос: подразделение или этап названы, "
    "фрагменты показаны выше. Повторный уточняющий вопрос ЗАПРЕЩЁН — выбери `answer` "
    "(точный ответ строго по фрагментам названного регламента, заполни `citations`) "
    "или `escalate` (если нужных сведений во фрагментах всё ещё нет). Верни тот же JSON."
)


async def repair_followup_clarify(
    client: ChatClient | None,
    messages: Sequence[Mapping[str, Any]],
    *,
    stats: _Stats,
    max_tokens: int,
) -> KuznitsaVerdict | None:
    """Repeat the verdict once when the model re-asks after an answered clarification.

    Returns the repeated verdict when it commits to `answer` or `escalate`, else `None`:
    a model that still asks is expressing a decision, and the caller keeps the original
    `clarify` (the loop guard still caps the rounds). A transport or schema failure also
    yields `None` — the caller proceeds as if there were no repair.
    """
    if client is None:
        return None
    repair_messages = [
        *messages,
        {"role": "user", "content": FOLLOWUP_CLARIFY_INSTRUCTION},
    ]
    try:
        stats.llm_calls += 1
        reply = await client.complete(
            repair_messages,
            temperature=0.0,
            max_tokens=max_tokens,
        )
    except Exception as exc:
        log.warning("follow-up clarify repair failed, keeping clarify: %s", exc)
        return None
    if reply.usage is not None:
        stats.prompt_tokens += reply.usage.prompt_tokens
        stats.completion_tokens += reply.usage.completion_tokens
    raw_clean, _ = strip_tool_markup(reply.content.strip())
    repaired = parse_kuznitsa_verdict(raw_clean)
    return repaired if repaired.decision in ("answer", "escalate") else None


async def repair_citations(
    client: ChatClient | None,
    messages: Sequence[Mapping[str, Any]],
    text: str,
    *,
    stats: _Stats,
    max_tokens: int,
) -> tuple[str, ...]:
    """Chunk ids from a repeated verdict, or `()` when the repeat named none.

    A transport or schema failure is not fatal: the caller falls through to the grounding
    guard, which is what it would have done without the repair. Only an `answer` verdict can
    repair - a model that changed its mind to `clarify` or `escalate` is expressing a
    decision, not supplying evidence.
    """
    if client is None:
        return ()
    repair_messages = [
        *messages,
        {"role": "assistant", "content": text},
        {"role": "user", "content": REPAIR_INSTRUCTION},
    ]
    try:
        stats.llm_calls += 1
        reply = await client.complete(
            repair_messages,
            temperature=0.0,
            max_tokens=max_tokens,
        )
    except Exception as exc:
        log.warning("citation repair failed, escalating: %s", exc)
        return ()
    if reply.usage is not None:
        stats.prompt_tokens += reply.usage.prompt_tokens
        stats.completion_tokens += reply.usage.completion_tokens
    raw_clean, _ = strip_tool_markup(reply.content.strip())
    repaired = parse_kuznitsa_verdict(raw_clean)
    return repaired.citations if repaired.decision == "answer" else ()
