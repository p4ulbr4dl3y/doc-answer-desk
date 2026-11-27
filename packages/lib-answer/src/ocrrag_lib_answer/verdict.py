"""Structured refusal verdict: the model reports "no data" as a field, not as a phrase.

A text marker is a guess about wording. A provider that honours `response_format` can
answer `{"answer": ..., "refusal": true}`, and then a refusal is a typed fact: it survives
a model that phrases its denial as "найти не удалось" without the marker, and it cannot be
turned into an answer by a stray citation in the same body.

The same reply shape works for one-shot (`plain`) and tool-calling (`agent`) answerers, so
the instruction and the tolerant parser live here instead of in one plugin.
"""

from __future__ import annotations

import json
from typing import Any, Final

JSON_INSTRUCTION: Final = (
    "\n\nФормат ответа: один JSON-объект без markdown и без пояснений:\n"
    '{{"refusal": <true, если точных данных нет, иначе false>,'
    ' "answer": "<ответ по правилам выше со ссылками [id], либо краткая причина отказа>"}}'
    "\nПервым ключом обязательно укажи refusal (true или false), затем answer."
    "\nЕсли в фрагментах нет точного ответа на запрошенный год/условие — сразу ставь refusal: true."
)

JSON_INSTRUCTION_THINKING: Final = (
    "\n\nФормат ответа: один JSON-объект без markdown и без пояснений вне JSON:\n"
    '{{"thinking": "<краткий анализ: проверка года, дат, субъектов и колонок таблицы>",'
    ' "refusal": <true, если точных данных нет или условия не совпадают, иначе false>,'
    ' "answer": "<ответ по правилам выше со ссылками [id], либо краткая причина отказа>"}}'
    "\nПорядок ключей: сначала thinking, затем refusal (true или false), затем answer."
    "\nВ thinking обязательно проверь: если в вопросе один год, а в фрагментах другой "
    "— зафиксируй несовпадение."
    "\nЕсли точного ответа на запрошенный год/условие нет — ставь refusal: true."
)

NATIVE_THINKING_INSTRUCTION: Final = (
    "\n\nОтветь строго в формате:"
    "\n<think>"
    "\n[краткий анализ: проверка года, дат, субъекта и колонок таблицы]"
    "\n</think>"
    '\n{"refusal": <true или false>, '
    '"answer": "<ответ с цитатами [id] или краткая причина отказа>"}'
    "\nПорядок ключей в JSON: refusal, затем answer."
)


# The schema the decoder is held to when the server can do grammars. It lives next to the parser
# on purpose: the keys a provider is forced to emit and the keys a parser reads are one decision,
# and a schema written in a yaml file somewhere else drifts from it invisibly. `tests` assert the
# two agree.
JSON_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "refusal": {"type": "boolean"},
        "answer": {"type": "string"},
    },
    "required": ["refusal", "answer"],
}

JSON_SCHEMA_THINKING: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "thinking": {"type": "string"},
        "refusal": {"type": "boolean"},
        "answer": {"type": "string"},
    },
    "required": ["thinking", "refusal", "answer"],
}


def json_schema_body(*, thinking: bool = False) -> dict[str, Any]:
    """The `response_format` that makes a structured verdict structural rather than hoped for."""
    schema = JSON_SCHEMA_THINKING if thinking else JSON_SCHEMA
    return {
        "type": "json_schema",
        "json_schema": {"name": "verdict", "strict": True, "schema": schema},
    }


def parse_verdict(text: str) -> tuple[str, bool] | None:
    """`(answer, refusal)` from a structured reply, or None when this is not JSON.

    Providers differ: one honours `response_format` exactly, another wraps the object in a
    Markdown fence, a third prepends a sentence. The outermost `{...}` wins; anything else
    returns None, and `None` is the report: the caller then keeps the text as written with
    `refused=None` instead of reading a refusal out of the prose (ADR-0113).
    """
    body = text.strip()
    if "</think>" in body:
        body = body.split("</think>", 1)[-1].strip()
    if body.startswith("```"):
        body = body.split("\n", 1)[-1]
        if body.rstrip().endswith("```"):
            body = body.rstrip()[:-3]
    start, end = body.find("{"), body.rfind("}")
    if start == -1 or end <= start:
        return None
    sub = body[start : end + 1]
    # The shipped prompt shows the object as `{{"refusal": ...}}` (double braces, see
    # `JSON_INSTRUCTION`), and a trained model copies what it reads. Unwrapping is the price of
    # that prompt: the parser has to accept the shape the model was taught to echo.
    while sub.startswith("{{") and sub.endswith("}}"):
        sub = sub[1:-1].strip()
    try:
        data = json.loads(sub)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    answer, refusal_flag = data.get("answer"), data.get("refusal")
    if not isinstance(answer, str) or not isinstance(refusal_flag, bool):
        return None
    return answer.strip(), refusal_flag
