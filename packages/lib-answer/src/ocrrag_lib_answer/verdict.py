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
from typing import Final

JSON_INSTRUCTION: Final = (
    "\n\nФормат ответа: один JSON-объект без markdown и без пояснений:\n"
    '{{"answer": "<ответ по правилам выше, со ссылками [id]>",'
    ' "refusal": <true, если данных нет, иначе false>}}'
    "\nВ поле answer - обычный ответ; в refusal - именно то, отвечают ли фрагменты на вопрос."
)


def parse_verdict(text: str) -> tuple[str, bool] | None:
    """`(answer, refusal)` from a structured reply, or None when this is not JSON.

    Providers differ: one honours `response_format` exactly, another wraps the object in a
    Markdown fence, a third prepends a sentence. The outermost `{...}` wins; anything else
    returns None so the caller falls back to the `ОТКАЗ:` marker instead of an empty answer.
    """
    body = text.strip()
    if body.startswith("```"):
        body = body.split("\n", 1)[-1]
        if body.rstrip().endswith("```"):
            body = body.rstrip()[:-3]
    start, end = body.find("{"), body.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(body[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    answer, refusal_flag = data.get("answer"), data.get("refusal")
    if not isinstance(answer, str) or not isinstance(refusal_flag, bool):
        return None
    return answer.strip(), refusal_flag
