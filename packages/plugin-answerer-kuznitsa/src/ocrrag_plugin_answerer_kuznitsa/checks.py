"""Post-verdict checks: is every figure in the answer on the page, and does it answer the ask.

A verified `chunk_id` proves the model read a fragment, not that the sentence it wrote is in
that fragment. Two cheap checks close the gap the case cares about most («ответ, дополненный
из знаний, не содержащихся в регламенте»):

- `unsupported_numbers` is deterministic: a deadline, an amount or a clause number in the
  answer must appear in the fragments it cites (or in the question it repeats);
- `judge_answers_question` is one short model call at temperature 0: an answer to «кто…?»
  that names no actor (a true sentence about a neighbouring rule) is not an answer.

Both feed one repair with explicit feedback; neither can invent evidence, because the
repaired verdict is resolved against the same `seen` chunks as the first one.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

import httpx
from ocrrag_core import Citation, Hit
from ocrrag_lib_answer import strip_citation_markers, strip_tool_markup
from ocrrag_lib_llm import ChatClient

from ._chat import _Stats
from .faithfulness import Inversion, content_stems, find_inversion, source_quote
from .settings import KuznitsaSettings
from .verdict import KuznitsaVerdict, parse_kuznitsa_verdict

log = logging.getLogger(__name__)

# A figure stands on its own: digits glued to letters are ids («ib2», «a1c43cf…»), not facts.
_NUMBER_RE: Final[re.Pattern[str]] = re.compile(r"(?<![^\W\d_])\d+(?:[.,]\d+)*(?![^\W\d_])")
_BRACKETS_RE: Final[re.Pattern[str]] = re.compile(r"\[[^\]\n]*\]")

JUDGE_PROMPT: Final[str] = (
    "Ты проверяешь ответ консультанта по регламентам. Оцени только одно: отвечает ли текст "
    "прямо на заданный вопрос.\n"
    "- Вопрос «кто …?» — ответ должен назвать роль, должность или подразделение, которое "
    "выполняет именно это действие.\n"
    "- Вопрос «когда / в какой срок / за сколько …?» — ответ должен назвать срок для того "
    "этапа и условия, о которых спросили.\n"
    "- Вопрос «можно ли …?» — ответ должен сказать да или нет (с условием).\n"
    "- Определение («что такое …?») — ответ должен объяснить термин.\n"
    "Ответ про соседнее правило, другой этап или другую роль — это НЕ ответ на вопрос.\n"
    'Верни строго JSON: {"answers_question": true|false, "reason": "кратко, что не так"}.'
)

JUDGE_SCHEMA: Final[dict[str, Any]] = {
    "type": "json_schema",
    "json_schema": {
        "name": "kuznitsa_judge",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "answers_question": {"type": "boolean"},
                "reason": {"type": "string"},
            },
            "required": ["answers_question", "reason"],
            "additionalProperties": False,
        },
    },
}


def _numbers(text: str) -> set[str]:
    return {m.group(0).replace(",", ".").rstrip(".") for m in _NUMBER_RE.finditer(text)}


def unsupported_numbers(answer: str, evidence: Iterable[str], question: str = "") -> list[str]:
    """Figures in the answer that no cited fragment (and not the question) contains.

    Citation markers are stripped first: chunk ids are hex and full of digits. A figure
    counts as supported when the same digits appear as a number in the evidence, so «9.3»
    matches «9.3.» and «5» matches «5 рабочих дней».
    """
    said = _numbers(_BRACKETS_RE.sub(" ", strip_citation_markers(answer)))
    if not said:
        return []
    known: set[str] = _numbers(question)
    for text in evidence:
        known |= _numbers(text)
    return sorted(said - known, key=lambda n: (len(n), n))


def _judge_payload(raw: str) -> tuple[bool, str] | None:
    cleaned, _ = strip_tool_markup(raw.strip())
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(cleaned[start : end + 1])
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("answers_question"), bool):
        return None
    return data["answers_question"], " ".join(str(data.get("reason") or "").split())[:300]


async def judge_answers_question(
    client: ChatClient | None,
    question: str,
    answer: str,
    *,
    stats: _Stats,
) -> tuple[bool, str] | None:
    """`(answers, reason)` from one temperature-0 call, or `None` when the judge is unusable.

    `None` means «no verdict» (transport error, prose instead of JSON): the caller keeps
    the answer, because a broken judge must not turn correct answers into escalations.
    The client carries `JUDGE_SCHEMA` as its response format (see `KuznitsaAnswerer.setup`).
    """
    if client is None:
        return None
    messages = [
        {"role": "system", "content": JUDGE_PROMPT},
        {
            "role": "user",
            "content": (
                f"Вопрос сотрудника: {question}\n\n"
                f"Ответ консультанта: {strip_citation_markers(answer).strip()}"
            ),
        },
    ]
    try:
        stats.llm_calls += 1
        reply = await client.complete(messages, temperature=0.0, max_tokens=160)
    except Exception as exc:
        log.warning("kuznitsa: answer judge failed, keeping the answer: %s", exc)
        return None
    if reply.usage is not None:
        stats.prompt_tokens += reply.usage.prompt_tokens
        stats.completion_tokens += reply.usage.completion_tokens
    return _judge_payload(reply.content)


async def repair_with_feedback(
    client: ChatClient | None,
    messages: Sequence[Mapping[str, Any]],
    answer: str,
    feedback: str,
    *,
    stats: _Stats,
    max_tokens: int,
) -> KuznitsaVerdict | None:
    """One more verdict after naming what is wrong with the first; `None` on failure."""
    if client is None:
        return None
    repair_messages = [
        *messages,
        {"role": "assistant", "content": answer},
        {
            "role": "user",
            "content": (
                f"Проверка ответа: {feedback}\n"
                "Найди в показанных фрагментах прямой ответ именно на вопрос сотрудника и "
                "верни `answer` с точными `citations`. Если прямого ответа во фрагментах нет, "
                "верни `escalate`. Ничего не добавляй от себя. Верни тот же JSON."
            ),
        },
    ]
    try:
        stats.llm_calls += 1
        reply = await client.complete(repair_messages, temperature=0.0, max_tokens=max_tokens)
    except Exception as exc:
        log.warning("kuznitsa: feedback repair failed: %s", exc)
        return None
    if reply.usage is not None:
        stats.prompt_tokens += reply.usage.prompt_tokens
        stats.completion_tokens += reply.usage.completion_tokens
    raw_clean, _ = strip_tool_markup(reply.content.strip())
    return parse_kuznitsa_verdict(raw_clean)


@dataclass(frozen=True, slots=True)
class CheckOutcome:
    """What the post-verdict checks decided: keep, replace with a repaired answer, or escalate."""

    action: Literal["keep", "replace", "escalate"]
    guard: str = ""
    verdict: KuznitsaVerdict | None = None
    detail: str = ""


async def verify_answer(
    *,
    client: ChatClient | None,
    judge_client: ChatClient | None,
    messages: Sequence[Mapping[str, Any]],
    question: str,
    text: str,
    evidence: Sequence[str],
    shown: Sequence[str],
    check_numbers: bool,
    check_relevance: bool,
    stats: _Stats,
    max_tokens: int,
    check_roles: bool = True,
    evidence_ids: Sequence[str] = (),
) -> CheckOutcome:
    """Run the role, number and relevance checks in that order; at most one repair in total."""
    feedback = ""
    guard = ""
    inversion = find_inversion(text, evidence) if check_roles else None
    if inversion is not None:
        guard = "role_guard"
        feedback = (
            "в ответе перепутаны роли относительно регламента: там сказано "
            f"«{inversion.source_sentence}»"
        )
    if not feedback and check_numbers:
        missing = unsupported_numbers(text, evidence, question)
        if missing:
            guard = "number_guard"
            feedback = (
                f"в ответе есть числа {', '.join(missing)}, которых нет в процитированных "
                "фрагментах регламента"
            )
    if not feedback and check_relevance:
        judged = await judge_answers_question(judge_client, question, text, stats=stats)
        if judged is not None and not judged[0]:
            guard = "relevance_guard"
            feedback = f"ответ не отвечает на заданный вопрос ({judged[1] or 'не по существу'})"
    if not feedback:
        return CheckOutcome("keep")

    repaired = await repair_with_feedback(
        client, messages, text, feedback, stats=stats, max_tokens=max_tokens
    )
    if inversion is not None:
        return _settle_inversion(repaired, inversion, evidence, evidence_ids, feedback)
    if repaired is not None and repaired.decision == "escalate":
        return CheckOutcome("escalate", guard, repaired, feedback)
    if repaired is not None and repaired.decision == "answer" and repaired.text.strip():
        # The repaired answer may cite other fragments, so its figures are checked against
        # everything the model was shown; a repeated invention is still an invention.
        if check_numbers and unsupported_numbers(repaired.text, shown, question):
            return CheckOutcome("escalate", "number_guard", None, feedback)
        return CheckOutcome("replace", guard, repaired, feedback)
    # The repair failed or wavered. An unsupported figure is a fabricated fact and does not
    # ship; a doubtful relevance verdict from a 2B judge is not strong enough to discard an
    # answer that cites real fragments.
    if guard == "number_guard":
        return CheckOutcome("escalate", guard, None, feedback)
    return CheckOutcome("keep", guard, None, feedback)


def _settle_inversion(
    repaired: KuznitsaVerdict | None,
    inversion: Inversion,
    evidence: Sequence[str],
    evidence_ids: Sequence[str],
    feedback: str,
) -> CheckOutcome:
    """Keep a repair that no longer swaps the roles; otherwise quote the regulation itself.

    A swapped rule is a false statement with a true citation, the one error the employee
    cannot catch by opening the source. The repaired answer is re-checked against the same
    fragments, and when the model insists, the answer becomes the fragment's own sentence:
    a verbatim rule is less fluent than a paraphrase, but it cannot say the opposite.
    """
    if repaired is not None and repaired.decision == "escalate":
        return CheckOutcome("escalate", "role_guard", repaired, feedback)
    if (
        repaired is not None
        and repaired.decision == "answer"
        and repaired.text.strip()
        and find_inversion(repaired.text, evidence) is None
    ):
        return CheckOutcome("replace", "role_guard", repaired, feedback)
    holder = next(
        (
            cid
            for cid, text in zip(evidence_ids, evidence, strict=False)
            if inversion.source_sentence in text
        ),
        "",
    )
    quote = KuznitsaVerdict(
        decision="answer",
        text=f"{source_quote(inversion)} [{holder}]" if holder else source_quote(inversion),
        citations=(holder,) if holder else (),
    )
    return CheckOutcome("replace", "role_guard_quote", quote, feedback)


# A citation that shares less than this share of the best citation's words with the answer
# supports nothing in it.
_WEAK_CITATION: Final = 0.5


def prune_weak_citations(
    text: str, citations: Sequence[Citation], seen: Mapping[str, Hit]
) -> list[Citation]:
    """Drop the listed citations that the answer does not rest on.

    A model that lists ids beside its prose (`citations` in the JSON verdict) adds the
    neighbours it read: «Приступать к работам без договора запрещается» came with the rule
    and two chunks about other clauses, and the reader opened a source that did not say it.
    A citation whose id the prose carries is the model's own claim and always stays; a
    listed one stays when it shares at least half as many of the answer's words as the
    best-supported citation does.
    """
    if len(citations) < 2:
        return list(citations)
    words = content_stems(text)
    if not words:
        return list(citations)

    def share(citation: Citation) -> float:
        hit = seen.get(citation.chunk_id)
        body = hit.chunk.text if hit is not None else citation.snippet
        return len(words & content_stems(body)) / len(words)

    shares = [share(c) for c in citations]
    floor = _WEAK_CITATION * max(shares)
    kept = [
        c
        for c, value in zip(citations, shares, strict=True)
        if f"[{c.chunk_id}]" in text or value >= floor
    ]
    return kept or list(citations)


def evidence_texts(citations: Sequence[Citation], seen: Mapping[str, Hit]) -> list[str]:
    """The full text of each cited fragment; a history citation falls back to its snippet."""
    return [seen[c.chunk_id].chunk.text if c.chunk_id in seen else c.snippet for c in citations]


def make_judge_client(
    settings: KuznitsaSettings, transport: httpx.AsyncBaseTransport | None
) -> ChatClient:
    """A client of its own: `ChatClient` fixes the response format per client, and the
    verdict client's schema would force the judge into a verdict."""
    body = dict(settings.extra_body)
    if settings.json_schema and "response_format" not in body:
        body["response_format"] = JUDGE_SCHEMA
    body.setdefault("chat_template_kwargs", {"enable_thinking": False})
    return ChatClient(
        settings.base_url,
        model=settings.model,
        api_key=settings.api_key,
        headers=settings.headers,
        extra_body=body,
        timeout_s=settings.timeout_s,
        retry_attempts=settings.retry_attempts,
        retry_backoff_s=settings.retry_backoff_s,
        transport=transport,
    )
