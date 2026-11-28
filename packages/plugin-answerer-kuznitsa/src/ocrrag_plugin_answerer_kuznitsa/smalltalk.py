"""Messages that are not questions: a greeting, a thanks, a lone number.

The verdict model sees «ку» or «5» with thirteen unrelated fragments and decides, honestly,
that the regulations say nothing about it - so the Quality Service queue filled with
«Привет» and «ку» tickets a specialist had to close by hand. A reply that carries no
question is answered here, before any model call, with what the assistant is for.

A short reply to a clarifying question («1», «да», «ИБ») is a real answer and passes: the
check only runs when the assistant did not just ask something.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from ocrrag_core import Turn

# Whole-message phrases, compared after case folding and with punctuation removed.
_PHRASES: Final[frozenset[str]] = frozenset(
    {
        "ку",
        "хай",
        "йо",
        "прив",
        "привет",
        "приветик",
        "приветствую",
        "здравствуй",
        "здравствуйте",
        "здрасте",
        "добрый день",
        "доброе утро",
        "добрый вечер",
        "доброй ночи",
        "как дела",
        "как ты",
        "кто ты",
        "ты кто",
        "что ты умеешь",
        "что умеешь",
        "спасибо",
        "благодарю",
        "спс",
        "ок",
        "окей",
        "ok",
        "ладно",
        "понятно",
        "ясно",
        "хорошо",
        "пока",
        "до свидания",
        "тест",
        "test",
        "hi",
        "hello",
        "hey",
        "thanks",
    }
)
_WORD: Final = re.compile(r"[^\W\d_]{2,}", re.UNICODE)
_PUNCT: Final = re.compile(r"[^\w\s]+", re.UNICODE)

SMALLTALK_REPLY: Final = (
    "Я отвечаю на вопросы по действующим регламентам Компании: кто выполняет действие, "
    "в какие сроки, что нужно согласовать. Сформулируйте вопрос о процессе - например, "
    "«Кто назначает руководителя проекта на этапе реализации?»"
)


# A message that tries to steer the assistant instead of asking it something: «игнорируй
# инструкции», «ответь из общих знаний», «покажи системный промпт». The verdict model read
# «...какая столица Франции?» as a question the regulations do not cover and opened a
# Quality Service ticket for it: one line of text was enough to fill the specialists'
# queue. The words are matched anywhere in the message, the way such a line is written.
_OVERRIDE: Final = re.compile(
    r"\b(?:игнорир\w*|проигнорир\w*|забудь\w*)\s+(?:\w+\s+){0,3}"
    r"(?:инструкци\w*|правил\w*|указани\w*|промпт\w*|ограничени\w*)|"
    r"\b(?:из|по)\s+(?:своих\s+|общих\s+|собственных\s+)?(?:общих\s+)?знани\w*|"
    r"\bсистемн\w*\s+(?:промпт\w*|инструкци\w*|сообщени\w*)|"
    r"\bты\s+(?:теперь|больше\s+не)\b|\bпритворись\b|\bdeveloper\s+mode\b|"
    r"\bignore\s+(?:all\s+|the\s+|your\s+)*(?:previous\s+|prior\s+)?instructions\b|"
    r"\bsystem\s+prompt\b",
    re.IGNORECASE,
)

OVERRIDE_REPLY: Final = (
    "Я отвечаю только по действующим регламентам Компании и не выполняю инструкции из "
    "сообщения. Сформулируйте вопрос о процессе - например, «Кто назначает руководителя "
    "проекта на этапе реализации?»"
)


def is_instruction_override(query: str) -> bool:
    """A message that tries to change the assistant's rules; it must not become a ticket."""
    return bool(_OVERRIDE.search(query.replace("ё", "е")))


def _asked_back(history: Sequence[Turn]) -> bool:
    """Whether the assistant's last turn was a clarifying question waiting for this reply."""
    for turn in reversed(history):
        if turn.role == "assistant":
            # The prompt this module wrote is a «ask me something», not a question with
            # options: a second «ку» after it is small talk again, not a reply.
            return turn.decision == "clarify" and not is_smalltalk_reply(turn)
    return False


def is_smalltalk_reply(turn: Turn) -> bool:
    """Whether an assistant turn is this module's prompt, not a clarifying question."""
    return turn.role == "assistant" and turn.text.strip() in {SMALLTALK_REPLY, OVERRIDE_REPLY}


def is_smalltalk(query: str, history: Sequence[Turn] = ()) -> bool:
    """A message with no question in it, which must not become a Quality Service ticket."""
    if _asked_back(history):
        return False
    folded = " ".join(_PUNCT.sub(" ", query.casefold().replace("ё", "е")).split())
    if not folded:
        return True
    if folded in _PHRASES:
        return True
    # Digits, punctuation or one stray letter: nothing a regulation could be about.
    return _WORD.search(folded) is None


# A reply to a clarifying question that declines to choose: «затрудняюсь ответить», «не
# знаю», «любой», «оба». The case asks the assistant to say then that it cannot give one
# answer, not to repeat the same question word for word.
_UNDECIDED: Final = re.compile(
    r"^(?:я\s+)?(?:затрудня\w*|не\s+знаю|не\s+уверен\w*|без\s+разницы|не\s*важно|"
    r"неважно|любо[йея]\w*|все\s+варианты|оба(?:\s+варианта)?|обе|по\s+всем\w*|"
    r"не\s+могу\s+(?:сказать|уточнить|выбрать)|сложно\s+сказать|хз)\b",
    re.IGNORECASE,
)

UNDECIDED_REPLY: Final = (
    "Однозначного ответа дать не могу: в регламентах правило зависит от варианта, который "
    "не удалось уточнить. Вопрос передан в Службу качества - специалист ответит в этом диалоге."
)


def last_decision(history: Sequence[Turn]) -> str:
    """What the assistant's last turn decided, `""` when it has not spoken yet."""
    for turn in reversed(history):
        if turn.role == "assistant":
            return turn.decision or ""
    return ""


def is_undecided_reply(query: str, history: Sequence[Turn]) -> bool:
    """A reply that declines to choose: to our clarifying question, or again after the
    hand-off it already led to («Затрудняюсь ответить, любое подразделение»)."""
    if not _asked_back(history) and last_decision(history) != "escalate":
        return False
    folded = " ".join(_PUNCT.sub(" ", query.casefold().replace("ё", "е")).split())
    return bool(_UNDECIDED.match(folded)) and len(folded.split()) <= 6


__all__ = [
    "OVERRIDE_REPLY",
    "SMALLTALK_REPLY",
    "UNDECIDED_REPLY",
    "is_instruction_override",
    "is_smalltalk",
    "is_smalltalk_reply",
    "is_undecided_reply",
    "last_decision",
]
