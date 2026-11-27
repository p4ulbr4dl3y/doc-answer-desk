"""The pieces of a served prompt, read back out of it.

A training row carries the whole conversation as the plugin would send it: the system prompt, then a
user turn with the question and the fragments already ranked and truncated. Anything that wants to
look at "the question" or "the fragments" separately - the refusal probes, the judge's training data
- has to parse that markup, and three copies of the same regex drift apart the way three copies of a
prompt did. One definition, with a test, is cheaper than three that agree today.

The markup comes from `ocrrag_lib_answer.hits`; if that changes shape, `tests/test_prompt_parts.py`
fails instead of the numbers quietly changing meaning.
"""

from __future__ import annotations

import json
import re
from typing import Final

# The question is the block after `Вопрос:`, up to the blank line before the fragments.
# `(.{0,400})` with DOTALL captured the fragments too, so a "question only" experiment was
# silently given 400 characters of the evidence it was supposed to be blind to.
QUESTION: Final = re.compile(r"Вопрос:[ \t]*(.+?)(?:\n\s*\n|$)", re.S)
FRAGMENT: Final = re.compile(r"^\[([0-9a-f]{6,})\]\s+document=\S+.*?$", re.M)


def question_of(prompt: list[dict[str, str]]) -> str:
    """The question part of the prompt: everything after the last `Вопрос:`."""
    text = served_user_turn(prompt)
    found = QUESTION.findall(text)
    return found[-1].strip() if found else text[-400:]


def served_user_turn(prompt: list[dict[str, str]]) -> str:
    """The user turn as text: the question *and* the fragments it was asked against."""
    return "\n".join(m.get("content", "") for m in prompt if m.get("role") == "user")


def split_hits(prompt: list[dict[str, str]]) -> tuple[str, list[str]]:
    """`(question, fragments)`: the fragments in the order the retriever served them.

    The question closes the user turn, so the last fragment ends where the `Вопрос:` block
    begins. Reading to the end of the turn instead would hand a judge the question as part of
    the evidence.
    """
    text = served_user_turn(prompt)
    asked = list(QUESTION.finditer(text))
    evidence = text[: asked[-1].start()] if asked else text
    heads = list(FRAGMENT.finditer(evidence))
    fragments = []
    for index, head in enumerate(heads):
        end = heads[index + 1].start() if index + 1 < len(heads) else len(evidence)
        fragments.append(evidence[head.end() : end].strip())
    return question_of(prompt), [fragment for fragment in fragments if fragment]


def completion_text(completion: str | list[dict[str, str]]) -> str:
    """The target as text: the export keeps it as a message list, an eval file as a string."""
    if isinstance(completion, list):
        return "".join(part.get("content", "") for part in completion if isinstance(part, dict))
    return completion


def answer_of(completion: str | list[dict[str, str]]) -> str:
    """The answer text of a target: the `answer` field of a verdict, or the prose itself."""
    body = completion_text(completion).strip()
    if body.startswith("{"):
        try:
            data = json.loads(body[body.find("{") : body.rfind("}") + 1])
        except json.JSONDecodeError:
            return body
        if isinstance(data, dict) and isinstance(data.get("answer"), str):
            return data["answer"]
    return body
