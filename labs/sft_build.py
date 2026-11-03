"""SFT/eval dataset builder: chunk -> question -> real window -> real answerer -> record.

Every record is produced by the pipeline that answers production traffic, not by a prompt
retyped in the script: the window comes from `pipeline.retrieve`, the prompt from the same
`select_hits`/`user_message` helpers the `plain` answerer calls, the target from
`pipeline.ask`. A dataset built any other way measures the script, not the system.

Two records per chunk:

  positive - the real retrieval window, the source chunk is in it;
  refusal  - the same question against a window built from *other* documents, where the
             fact cannot be, and a judge confirmed the fact is absent.

Refusals are built by substitution, not by cutting the source chunk out: the corpus keeps
several editions of the same report, so the fact usually survives the cut (measured: 16 of
30 cut-outs were still answerable). Two more variants are recorded without a model call:
`duplicate` (another chunk in the window states the fact) and `ambiguous` (the judge said
the substituted window still answers).

    uv run python labs/sft_build.py --plain 24 --table 6 --concurrency 6
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

import sft_cache
import sft_rig
import sft_runs
import yaml
from ocrrag_core import LlmFailed, load_spec, pack
from ocrrag_core.pipeline import Pipeline
from ocrrag_lib_answer import user_message
from ocrrag_lib_llm import ChatClient
from ocrrag_plugin_answerer_plain.answerer import select_hits
from ocrrag_plugin_answerer_plain.settings import PlainSettings, served_system_prompt

PRICES = sft_runs.PRICES_USD_PER_TOKEN
PRICE_IN, PRICE_OUT = PRICES["input"], PRICES["output"]

RETRIES = 3
RETRY_BACKOFF = 10.0

QUESTION_PROMPT = """Ты готовишь данные для проверки ассистента по документам.

Ниже один фрагмент документа. Придумай ОДИН вопрос по-русски, на который этот фрагмент
отвечает полностью и точно: ответ - конкретный факт из текста (число, дата, название,
перечень), а не общие рассуждения.

Требования:
- вопрос звучит как вопрос пользователя, а не как задание по тексту;
- ответ нельзя дать, не прочитав фрагмент;
- нельзя упоминать сам фрагмент ("в этом фрагменте", "в тексте выше");
- без подсказок о том, где искать.

Запрещено спрашивать про:
- разметку и вёрстку: rowspan, colspan, <tr>, <td>, "сколько столбцов объединяет";
- сноски и примечания ("о чём говорится в сноске 52");
- номера страниц и оглавление ("на какой странице", "в каком разделе оглавления");
- сам фрагмент ("в этом фрагменте", "в тексте выше", "что сказано в абзаце").

Ответ должен укладываться в одну строку и не быть перечнем длиннее пяти пунктов.

Верни JSON: {"question": "...", "answer": "точная строка из фрагмента, где лежит факт"}.
"""

# The measured failure of v3 is a table read: "третий по счёту MoM" came back as 2,4 instead of
# 5,8, "прирост за месяц" was taken from the row instead of the last column. The question is
# not the model's problem there - it is the *teacher's*: a generic question about a table lets
# a single number in view answer it, so the answer never has to name a row or a column. This
# prompt forces the harder question, the one production actually receives.
TABLE_QUESTION_PROMPT = """Ты готовишь данные для проверки ассистента по документам с таблицами.

Ниже фрагмент документа с таблицей. Придумай ОДИН вопрос по-русски, ответ на который -
одно число из одной ячейки этой таблицы.

Требования:
- в вопросе названы и строка (показатель), и столбец (год, период, категория), чтобы
  подходила ровно одна ячейка: "какова величина X за 2025 год", "сколько составил Y
  на конец периода";
- нельзя задавать вопрос, на который отвечает единственное число во всём фрагменте:
  в таблице почти всегда несколько чисел, и вопрос должен требовать выбора нужного;
- можно просить сравнение двух ячеек, если обе названы явно ("на сколько вырос X с 2024
  по 2025 год") - но обе должны быть в таблице;
- вопрос звучит как вопрос пользователя, а не как задание по тексту;
- нельзя упоминать сам фрагмент, таблицу, строки и столбцы ("в таблице", "во второй
  строке", "в этом фрагменте");
- ответ должен укладываться в одну строку.

Запрещено спрашивать про разметку и вёрстку (rowspan, colspan, <tr>, <td>), сноски,
номера страниц и оглавление.

Верни JSON: {"question": "...", "answer": "значение ячейки и название строки, откуда оно"}.
"""

JUDGE_PROMPT = """Ты проверяешь, можно ли ответить на вопрос по фрагментам.

Ответь строго JSON {"answerable": true|false}:
- true, если хотя бы в одном фрагменте есть факт, которым вопрос закрывается полностью;
- false, если факта нет, он относится к другому периоду/документу/категории или фрагменты
  отвечают на другую тему.

Вопрос: %s
"""


# The prompt forbids these, and a 1-in-20 chunk still slips through: a table chunk gets
# asked "how many cells are merged", which no answerer can generalise from. Prompt guards
# are advisory, so the pattern is checked after generation - before the judge call.
BAD_QUESTION = re.compile(
    r"colspan|rowspan|<t[rd]>|ячеек объедин|объедин\w* по горизонтали|объедин\w* по вертикали"
    r"|в сноск|на какой странице|оглавлен|в этом фрагменте|в тексте выше"
    # A question phrased about the table's own geometry is not a question a user asks, and the
    # served model was never taught to answer it. The table prompt forbids these; a 1-in-20
    # chunk slips through anyway, so the pattern is the guard that actually holds.
    r"|в таблиц|в строке|во второй строк|в последн\w* строк|в столбц|в графе"
    r"|в предпоследн\w* строк",
    re.IGNORECASE,
)


def bad_question(question: str) -> bool:
    return bool(BAD_QUESTION.search(question))


def norm(text: str) -> str:
    return re.sub(
        r"\s+", " ", re.sub(r"[«»\"'`*_]", "", text.casefold().replace("\u00a0", " "))
    ).strip()


def digits(text: str) -> str:
    return re.sub(r"[^0-9a-zа-я]+", "", text)


NUMBERS = re.compile(r"\d[\d \u00a0]*(?:[.,]\d+)?")


def _tighten(text: str) -> str:
    """Drop the spaces inside numbers: `106 350` and `106350` are the same cell."""
    return re.sub(r"(?<=\d)[ \u00a0](?=\d)", "", text or "")


def _numbers_agree(haystack: str, needle: str) -> bool:
    """The value is the first number of a cell reference; the rest only if they are not noise.

    `1 961 — строка «9.6. Проценты просроченные»` carries a section number that no answer
    repeats, and `106 350 — строка «1 семестр»` carries a bare `1`. Requiring every digit
    would call a correct answer wrong, so the value is checked strictly and the others only
    when they are long enough to be a year or a sum.
    """
    hay = _tighten(haystack)
    for index, raw in enumerate(NUMBERS.findall(_tighten(needle))):
        number = re.sub(r"[^\d.,]", "", raw).strip(".,")
        digits_here = re.sub(r"\D", "", number)
        if not digits_here or (index > 0 and len(digits_here) < 3):
            continue
        # A boundary, not a substring: `387` must not be found inside `1387`.
        if not re.search(rf"(?<![\d.,]){re.escape(number)}(?![\d])", hay):
            return False
    return True


# The words a cell reference uses to point at itself, not to say what the value is.
# Months are here on purpose: an answer repeats the period it was asked about, so `август`
# agrees with itself in every row of the column and proves nothing about the row.
BOILERPLATE = {
    "строка",
    "строке",
    "строки",
    "столбец",
    "столбце",
    "столбца",
    "таблица",
    "таблице",
    "графа",
    "графе",
    "значение",
    "период",
    "периоде",
    "данные",
    "ячейка",
    "ячейке",
    "январь",
    "январе",
    "февраль",
    "феврале",
    "март",
    "марте",
    "апрель",
    "апреле",
    "июнь",
    "июне",
    "июль",
    "июле",
    "август",
    "августе",
    "сентябрь",
    "сентябре",
    "октябрь",
    "октябре",
    "ноябрь",
    "ноябре",
    "декабрь",
    "декабре",
    "годовых",
    "месяц",
    "месяце",
}


def _label_words(reference: str) -> list[str]:
    words = []
    for token in norm(reference).split():
        word = re.sub(r"[^a-zа-яё]", "", token)
        if len(word) > 3 and not word.isdigit() and word not in BOILERPLATE:
            words.append(word)
    return words


def _words_agree(haystack: str, needle: str, share: float = 0.5) -> bool:
    """Half of the label has to travel with the number, or a neighbouring cell passes.

    Deliberately strict: a rejected row costs one paid answer, an accepted wrong cell teaches
    the model to read the wrong column - which is the failure this whole top-up exists for.
    """
    words = _label_words(needle)
    if not words:
        return True
    # Russian inflects: the reference says `постановление`, the answer says `постановлением`.
    # A five-letter stem is the cheapest thing that survives case endings and still separates
    # `фармацевтика` from `металлургия`.
    hay_words = [re.sub(r"[^a-zа-яё]", "", token) for token in norm(haystack).split()]
    hay_words = [word for word in hay_words if word]

    def matched(word: str) -> bool:
        stem = word[:5]
        return any(other.startswith(stem) or stem.startswith(other[:5]) for other in hay_words)

    return sum(1 for word in words if matched(word)) / len(words) >= share


def fact_in(haystack: str, needle: str) -> bool:
    """Is the fact really there: the same numbers, and the words around them.

    The reference for a table is a cell, not a sentence - `38,7 — Образование` - so a literal
    substring test answers "no" for every correct answer and made `fact_in_answer` read 21/30
    when the teacher was right. Numbers are the fact for a table; the label words say which
    cell, and both have to hold or a number from the neighbouring column passes.
    """
    if not (needle or "").strip():
        return False
    if norm(needle) in norm(haystack):
        return True
    if not _numbers_agree(haystack, needle):
        return False
    return _words_agree(haystack, needle)


def contains(haystack: str, needle: str) -> bool:
    """The reference string, or the same digits/letters with punctuation and spaces gone."""
    needle_n, haystack_n = norm(needle), norm(haystack)
    return bool(needle_n) and (needle_n in haystack_n or digits(needle_n) in digits(haystack_n))


def split_of(document_id: str) -> str:
    """Split by document, never by question: one document must not straddle train and test."""
    bucket = int(hashlib.sha256(document_id.encode()).hexdigest()[:8], 16) % 100
    return "train" if bucket < 80 else "val" if bucket < 90 else "test"


def category_of(
    *, kind: str, reference: str, variant: str, position: int | None, same_topic: bool
) -> str:
    """The slice this row will be measured on. Without it the spend is unauditable.

    A refusal is the only place where "same topic" matters: the substitution window is built
    from other documents of the same corpus, so a refusal that lands on a near neighbour is
    the hard one, and a refusal on an unrelated document teaches nothing new.
    """
    if variant != "positive":
        return "refusal-near-miss" if same_topic else "refusal-empty"
    if kind == "table" and re.search(r"\d", reference):
        return "table-cell"
    if position is not None and position >= 2:
        return "deep-window"
    return "plain"


def _list_usd(attrs: dict[str, str]) -> float | None:
    """List price of the call behind this answer, from the live reply or the cache record."""
    value = attrs.get("list_cost_usd")
    return round(float(value), 8) if value else None


def extract_json(text: str) -> dict[str, Any]:
    body = text.strip()
    if body.startswith("```"):
        body = re.sub(r"^```[a-z]*\s*|\s*```$", "", body)
    match = re.search(r"\{.*\}", body, re.S)
    if not match:
        raise ValueError(f"no json in {text[:120]!r}")
    return json.loads(match.group(0))


def shim_spec(path: Path, base_url: str, model: str, timeout_s: float) -> Path:
    """The same spec with the primary answerer pointed at the `agy` shim.

    Only the transport changes. The window, the prompt, the schema and the verdict parsing
    stay the plugin's own, which is the whole reason the shim exists: a teacher reached by a
    second code path would drift, and that drift has already cost a full dataset once.
    """
    data = yaml.safe_load(path.read_text())
    stages = data.get("stages") or []
    primary = next(
        stage for stage in stages if stage.get("port") == "answerer" and "id" not in stage
    )
    config = dict(primary.get("config") or {})
    # The shim takes no key and no vendor headers, and `ammends nothing`: `response_format`
    # and `json_verdict` stay, so `agy --json-schema` is what enforces the shape.
    for key in ("api_key", "headers", "repair_truncated"):
        config.pop(key, None)
    config["base_url"] = base_url
    config["model"] = model
    config["timeout_s"] = timeout_s
    # Two retries of a 30 s teacher call must not look like a stuck run.
    config["retry_attempts"] = 1
    primary["config"] = config
    out = path.with_name("spec.teacher.yaml")
    out.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
    out.chmod(0o600)
    return out


class Builder:
    """One chunk at a time: question, window, positive, substitution, judge, refusal."""

    def __init__(
        self, spec: Any, pipeline: Pipeline, teacher_config: dict[str, Any] | None = None
    ) -> None:
        config = spec.primary_answerer().config
        self.config = config
        # Who invents the question and judges the refusal is *not* who answers it. The answer
        # has to come from the model we are distilling from, but a question is a cheap 400
        # token call and sending it to a reasoning teacher costs 20 s and a thinking budget
        # for nothing. `teacher_config` is the same stage before the endpoint was swapped.
        ask = teacher_config or config
        body = {k: v for k, v in (ask.get("extra_body") or {}).items() if k != "response_format"}
        self.teacher = ChatClient(
            ask["base_url"],
            model=ask["model"],
            api_key=ask.get("api_key", ""),
            headers=ask.get("headers", {}),
            extra_body=body,
            timeout_s=120.0,
        )
        self.question_teacher = str(ask.get("model") or "")
        known = set(PlainSettings.model_fields)
        extra = set(config) - known
        if extra:
            raise ValueError(f"answerer config has keys PlainSettings rejects: {sorted(extra)}")
        self.settings = PlainSettings(**{k: v for k, v in config.items() if k in known})
        # Provenance per row: a dataset mixed from two teachers cannot be debugged without
        # knowing which row came from which one. Three keys, one dict, so a record cannot be
        # written from a `meta` that forgot them - which is exactly what happened once.
        self.provenance = {
            "answerer": str(config.get("model") or ""),
            "question_teacher": self.question_teacher,
            "system_prompt_sha": hashlib.sha256(
                served_system_prompt(self.settings).encode()
            ).hexdigest()[:16],
        }
        self.pipeline = pipeline
        # A refusal row costs a second teacher call per chunk. On a soak that doubles the wall
        # clock, and the dataset only needs 30-35% refusals, not one per chunk. The choice is a
        # hash of the chunk, so a resumed run makes exactly the same decisions.
        self.negatives_share = 1.0
        self.run: sft_runs.Run | None = None
        # Only a provider that publishes a price can be charged in dollars.
        self.priced = bool(config.get("api_key"))
        self.cost = {"prompt": 0, "completion": 0, "calls": 0, "unpriced": 0}
        self.titles: dict[str, str] = {}

    def messages(self, question: str, hits: Any) -> tuple[list[dict[str, str]], list[str]]:
        """Exactly the prompt production sends, rebuilt from the same helpers."""
        shown_text, shown = select_hits(
            hits,
            max_hits=self.config.get("max_hits", 8),
            max_hit_chars=self.config.get("max_hit_chars", 1200),
            max_chars=self.config.get("max_context_chars", 12000),
        )
        # The prompt comes from the plugin, not from this file. It used to be rebuilt here from a
        # spec key, and a spec without that key sent "" to the provider: 1356 paid answers were
        # produced without the rules production sends. Now the builder cannot differ from serving.
        system = served_system_prompt(self.settings)
        return (
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user_message(question, shown_text)},
            ],
            [hit.chunk.id for hit in shown],
        )

    def shown_text(self, hits: Any) -> str:
        text, _ = select_hits(
            hits,
            max_hits=self.config.get("max_hits", 8),
            max_hit_chars=self.config.get("max_hit_chars", 1200),
            max_chars=self.config.get("max_context_chars", 12000),
        )
        return text

    def meter(self, prompt: int, completion: int) -> float | None:
        """Tokens are always counted; money only when the provider names a price.

        `agy` bills a flat subscription and reports no `cost`, so multiplying its tokens by
        the provider's rate would invent a $0.23 that nobody was charged. The zero is the exact
        shape of the lie that once hid $6.25, so the honest value here is `None`.
        """
        self.cost["prompt"] += prompt
        self.cost["completion"] += completion
        self.cost["calls"] += 1
        if not self.priced:
            self.cost["unpriced"] += 1
            return None
        return prompt * PRICE_IN + completion * PRICE_OUT

    def usage_of(self, attrs: dict[str, str]) -> dict[str, Any]:
        return {
            "prompt": attrs.get("prompt_tokens"),
            "completion": attrs.get("completion_tokens"),
            "cached": attrs.get("cached_tokens"),
            "reasoning": attrs.get("reasoning_tokens"),
            "cost_usd": attrs.get("cost_usd"),
            "list_cost_usd": attrs.get("list_cost_usd"),
        }

    async def question(self, chunk: dict[str, Any]) -> tuple[str, str]:
        prompt = TABLE_QUESTION_PROMPT if chunk["kind"] == "table" else QUESTION_PROMPT
        messages = [{"role": "user", "content": f"{prompt}\n\nФрагмент:\n{chunk['text']}"}]
        # The model sometimes leaves a long quoted answer unterminated and the reply has no
        # JSON at all. The cache is keyed by the whole request, so an identical retry would
        # replay the same broken bytes forever: every attempt must differ, or the chunk is
        # permanently poisoned (45 chunks were left behind by exactly this).
        last: Exception | None = None
        for attempt, (temperature, max_tokens) in enumerate(
            ((0.0, 400), (0.4, 500), (0.8, 600)), 1
        ):
            with sft_runs.tag(
                f"question:{chunk['chunk_id']}" + (f":{attempt}" if attempt > 1 else "")
            ):
                reply = await self.teacher.complete(
                    messages, max_tokens=max_tokens, temperature=temperature
                )
            usage = reply.usage
            self.meter(usage.prompt_tokens if usage else 0, usage.completion_tokens if usage else 0)
            try:
                made = extract_json(reply.content)
            except (ValueError, json.JSONDecodeError) as exc:
                last = exc
                continue
            return made["question"], made["answer"]
        raise ValueError(f"no json after 3 attempts: {last}")

    async def answerable(self, question: str, hits: Any, chunk_id: str = "") -> bool | None:
        """The judge is the negative's only gate: it must be sure the fact is absent."""
        try:
            with sft_runs.tag(f"judge:{chunk_id}"):
                reply = await self.teacher.complete(
                    [
                        {"role": "system", "content": "Ты - строгий проверяющий."},
                        {
                            "role": "user",
                            "content": JUDGE_PROMPT % question
                            + f"\nФрагменты:\n{self.shown_text(hits)}",
                        },
                    ],
                    max_tokens=40,
                )
            verdict = extract_json(reply.content).get("answerable")
        except (ValueError, KeyError, json.JSONDecodeError):
            return None  # a judge failure must not lose the sample, it only blocks the negative
        usage = reply.usage
        self.meter(usage.prompt_tokens if usage else 0, usage.completion_tokens if usage else 0)
        return bool(verdict) if verdict is not None else None

    async def window(self, question: str, chunk_id: str, ns: str = "") -> list[Any]:
        started = time.time()
        hits = await self.pipeline.retrieve(question, k=self.pipeline.spec.options.retrieve.k)
        seconds_retrieve = time.time() - started
        context = self.pipeline.spec.options.answer.context
        packed = pack(hits, max_per_document=context.max_per_document, reorder=context.reorder)
        if self.run is not None:
            retrieved = [hit.chunk.id for hit in hits]
            packed_ids = [hit.chunk.id for hit in packed]
            self.run.window(
                {
                    "chunk_id": chunk_id,
                    "question": question,
                    "ns": ns,
                    "k": self.pipeline.spec.options.retrieve.k,
                    "retrieved": len(hits),
                    "packed": len(packed),
                    "seconds_retrieve": round(seconds_retrieve, 3),
                    "source_rank_retrieve": (
                        retrieved.index(chunk_id) if chunk_id in retrieved else None
                    ),
                    "source_rank_packed": (
                        packed_ids.index(chunk_id) if chunk_id in packed_ids else None
                    ),
                    "hits": [
                        {
                            "chunk_id": hit.chunk.id,
                            "document_id": hit.chunk.document_id,
                            "score": hit.score,
                            "score_kind": hit.score_kind,
                            "page_from": hit.chunk.page_from,
                            "page_to": hit.chunk.page_to,
                            "chars": len(hit.chunk.text),
                            "text": hit.chunk.text,
                        }
                        for hit in packed
                    ],
                }
            )
        return packed

    async def negative(
        self,
        chunk: dict[str, Any],
        question: str,
        reference: str,
        meta: dict[str, Any],
        records: list[dict[str, Any]],
        window: list[Any],
    ) -> list[dict[str, Any]]:
        """The same question against a window where the fact cannot be.

        Kept apart from `sample` so a chunk whose own fragment falls out of the served
        window can still yield a refusal row: a refusal is about the *other* window, and
        it does not depend on the positive succeeding. The retrieved `window` is passed in:
        # re-retrieving would cost a second search and could return a different one.
        """
        # The same question against a window where the fact cannot be: other documents of
        # the same kind, ranked by title overlap so the substitute stays plausible.
        source_title = self.titles.get(chunk["document_id"], "")
        substitutes = sorted(
            (
                hit
                for hit in window
                if hit.chunk.document_id != chunk["document_id"]
                and not fact_in(hit.chunk.text, reference)
            ),
            key=lambda hit: sft_rig.topic_overlap(
                source_title, self.titles.get(hit.chunk.document_id, "")
            ),
            reverse=True,
        )
        elsewhere = [
            hit.chunk.id
            for hit in window
            if hit.chunk.id != chunk["chunk_id"] and fact_in(hit.chunk.text, reference)
        ]
        variant = "duplicate" if elsewhere else None
        answerable = (
            await self.answerable(question, substitutes, chunk["chunk_id"]) if substitutes else None
        )
        if answerable is not False:
            records.append(
                {
                    "meta": meta
                    | {
                        "variant": variant or "ambiguous",
                        # No target at all: kept as evidence about the generator, not as a row.
                        "usable": False,
                        "fact_elsewhere": elsewhere,
                        "judge_answerable": answerable,
                        "asked": False,
                    },
                    "question": question,
                    "reference": reference,
                    "messages": [],
                    "target": {"text": "", "refused": None, "citations": []},
                    "checks": {"negative_clean": False},
                    "usage": {},
                    "usd": 0.0,
                    "reasoning": None,
                }
            )
            return records

        with sft_runs.tag(f"answer:refusal:{chunk['chunk_id']}"):
            answer = await self.pipeline.ask(question, hits=substitutes)
        messages, shown_ids = self.messages(question, substitutes)
        attrs = answer.attrs or {}
        cost = self.meter(
            int(attrs.get("prompt_tokens") or 0), int(attrs.get("completion_tokens") or 0)
        )
        records.append(
            {
                "meta": meta
                | {
                    "variant": "refusal",
                    # A refusal on a window that really lacks the fact is the trained behaviour;
                    # one that answers anyway is a broken negative and must not be served as one.
                    "usable": bool(answer.refused),
                    "category": category_of(
                        kind=chunk["kind"],
                        reference=reference,
                        variant="refusal",
                        position=None,
                        same_topic=bool(substitutes)
                        and sft_rig.topic_overlap(
                            source_title, self.titles.get(substitutes[0].chunk.document_id, "")
                        )
                        >= 4,
                    ),
                    "fact_elsewhere": elsewhere,
                    "judge_answerable": answerable,
                    "asked": True,
                    "substituted": [hit.chunk.id for hit in substitutes],
                },
                "question": question,
                "reference": reference,
                "messages": messages,
                "target": {
                    "text": answer.text,
                    "refused": answer.refused,
                    "citations": [c.chunk_id for c in answer.citations],
                },
                "checks": {
                    "negative_clean": True,
                    "refused_as_expected": answer.refused,
                    "source_in_window": chunk["chunk_id"] in shown_ids,
                },
                "usage": self.usage_of(attrs),
                "usd": round(cost, 8) if cost is not None else None,
                # What the call cost when it was generated, even if this build replayed the cache:
                # otherwise a rebuilt dataset reports 0 everywhere and the spend is unauditable.
                "list_usd": _list_usd(attrs),
                "reasoning": None,
            }
        )
        return records

    async def sample(self, chunk: dict[str, Any]) -> list[dict[str, Any]]:
        question, reference = await self.question(chunk)
        meta = {
            "chunk_id": chunk["chunk_id"],
            "document_id": chunk["document_id"],
            "kind": chunk["kind"],
            "split": split_of(chunk["document_id"]),
            "source": "synthetic",
            "pipeline_ns": chunk["ns"],
            **self.provenance,
        }
        if bad_question(question):
            # Keep the chunk and the question as a label: a rejected question is data about
            # the generator, and a requeue is a new call, not a loss.
            return [
                {
                    "meta": meta | {"variant": "rejected-question", "asked": False},
                    "question": question,
                    "reference": reference,
                    "messages": [],
                    "target": {"text": "", "refused": None, "citations": []},
                    "checks": {"question_guard": True},
                    "usage": {},
                    "usd": 0.0,
                    "reasoning": None,
                }
            ]
        window = await self.window(question, chunk["chunk_id"], chunk["ns"])
        records: list[dict[str, Any]] = []
        meta = {
            "chunk_id": chunk["chunk_id"],
            "document_id": chunk["document_id"],
            "kind": chunk["kind"],
            "split": split_of(chunk["document_id"]),
            "source": "synthetic",
            "pipeline_ns": chunk["ns"],
            **self.provenance,
        }

        messages, shown_ids = self.messages(question, window)
        # Where in the served window the asked fragment sits. A teacher that only ever sees
        # the fact in the first block teaches a model that never has to look for it: measured
        # on the first 1356 rows, 70% of them had the source chunk at position 0.
        position = shown_ids.index(chunk["chunk_id"]) if chunk["chunk_id"] in shown_ids else None
        # The fact can survive even when the fragment the question came from does not: the
        # window holds other documents, and one of them sometimes carries the same sentence.
        # Then the question is answerable with what the served model would really see, so the
        # only case worth skipping is a window that lacks the fact altogether.
        ref_in_window = any(fact_in(hit.chunk.text, reference) for hit in window)
        if position is None and not ref_in_window:
            # On the pilot this was 4 rows of 30 at 12000 chars, all of them tables: the
            # served window is the production window, so a target asked from a fragment
            # production never shows is a target the model can never reproduce.
            self.cost["window_miss"] = self.cost.get("window_miss", 0) + 1
            records.append(
                {
                    "meta": meta
                    | {
                        "variant": "window-miss",
                        "usable": False,
                        "ref_in_window": any(fact_in(hit.chunk.text, reference) for hit in window),
                        "source_position": None,
                        "category": "window-miss",
                    },
                    "question": question,
                    "reference": reference,
                    "messages": messages,
                    "target": {"text": "", "refused": None, "citations": []},
                    "checks": {"source_in_window": False},
                    "usage": {},
                    "usd": None,
                    "reasoning": None,
                }
            )
            if self.skip_negative(chunk["chunk_id"]):
                return records
            return await self.negative(chunk, question, reference, meta, records, window)
        with sft_runs.tag(f"answer:positive:{chunk['chunk_id']}"):
            answer = await self.pipeline.ask(question, hits=window)
        attrs = answer.attrs or {}
        cost = self.meter(
            int(attrs.get("prompt_tokens") or 0), int(attrs.get("completion_tokens") or 0)
        )
        variant = "positive" if not answer.refused else "positive-refused"
        records.append(
            {
                "meta": meta
                | {
                    "variant": variant,
                    # A teacher that refuses while the fact is in the window is teaching the
                    # model to refuse good evidence: kept for the record, never trained on.
                    # Both halves are required: a refusal on a visible fact teaches the model
                    # to refuse evidence, and an answer without the reference number teaches it
                    # the wrong cell - the exact v3 failure the top-up exists to fix.
                    "usable": not answer.refused and ref_in_window,
                    "ref_in_window": ref_in_window,
                    "source_position": position,
                    "category": category_of(
                        kind=chunk["kind"],
                        reference=reference,
                        variant=variant,
                        position=position,
                        same_topic=False,
                    ),
                },
                "question": question,
                "reference": reference,
                "messages": messages,
                "target": {
                    "text": answer.text,
                    "refused": answer.refused,
                    "citations": [c.chunk_id for c in answer.citations],
                },
                "checks": {
                    "fact_in_window": ref_in_window,
                    "ref_in_chunk": contains(chunk["text"], reference),
                    "source_in_window": chunk["chunk_id"] in shown_ids,
                    "source_cited": chunk["chunk_id"] in {c.chunk_id for c in answer.citations},
                    "fact_in_answer": fact_in(answer.text, reference),
                },
                "usage": self.usage_of(attrs),
                "usd": round(cost, 8) if cost is not None else None,
                # What the call cost when it was generated, even if this build replayed the cache:
                # otherwise a rebuilt dataset reports 0 everywhere and the spend is unauditable.
                "list_usd": _list_usd(attrs),
                "reasoning": None,
            }
        )
        if self.skip_negative(chunk["chunk_id"]):
            return records
        return await self.negative(chunk, question, reference, meta, records, window)

    def skip_negative(self, chunk_id: str) -> bool:
        """Deterministic per chunk, so a resumed run skips exactly the same refusals."""
        if self.negatives_share >= 1.0:
            return False
        bucket = int(hashlib.sha256(chunk_id.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
        return bucket >= self.negatives_share


def _shard_arg(value: str) -> tuple[int, int] | None:
    """`2/3` -> (2, 3). A malformed shard is an error: silently building everything would mean
    two builders paying for the same chunks, which is the thing the flag exists to prevent."""
    text = (value or "").strip()
    if not text:
        return None
    index, _, total = text.partition("/")
    try:
        parsed = (int(index), int(total))
    except ValueError as exc:
        raise SystemExit(f"--shard wants i/n, got {value!r}") from exc
    if parsed[1] < 1 or not 0 <= parsed[0] < parsed[1]:
        raise SystemExit(f"--shard {value!r} is outside 0..n-1/n")
    return parsed


def _resume_dir(value: str | None) -> Any:
    """`--resume latest` picks the newest run; a path picks that one; nothing starts fresh."""
    if not value:
        return None
    if value == "latest":
        candidates = sorted(p for p in sft_runs.ROOT.glob("*") if p.is_dir())
        if not candidates:
            raise SystemExit(f"no run to resume under {sft_runs.ROOT}")
        return candidates[-1]
    path = Path(value).expanduser()
    if not path.is_dir():
        raise SystemExit(f"not a run directory: {path}")
    return path


async def build(args: argparse.Namespace) -> int:
    sft_cache.install()
    rendered = sft_rig.render_spec()
    original = load_spec(rendered)
    spec = original
    if args.answerer_base_url:
        spec = load_spec(
            shim_spec(rendered, args.answerer_base_url, args.answerer_model, args.answerer_timeout)
        )
    teacher_config = original.primary_answerer().config if spec is not original else None
    print(
        f"answerer: {spec.primary_answerer().config['model']} at "
        f"{spec.primary_answerer().config['base_url']}, "
        f"question teacher: {(teacher_config or spec.primary_answerer().config)['model']}"
    )
    exclude: set[str] = set()
    for path in sorted(Path(args.dataset_dir).expanduser().glob("plain-v1*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                exclude.add(json.loads(line)["meta"]["chunk_id"])
    # Every earlier run is paid work too, and a top-up started from the dataset directory alone
    # would happily re-ask the chunks a previous run already answered. The run being resumed is
    # the single exception: its chunks are skipped by `run.done`, not by this filter.
    resumed = Path(args.resume).expanduser() if args.resume and args.resume != "latest" else None
    for path in sorted(sft_runs.ROOT.glob("*/records.jsonl")):
        if resumed and path.parent == resumed:
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                exclude.add(json.loads(line)["meta"]["chunk_id"])
    print(f"chunks already paid for: {len(exclude)}")
    chunks = sft_rig.pick_chunks(
        args.plain,
        args.table,
        args.per_document,
        (args.min_chars, args.max_chars),
        args.split or "",
        exclude,
        _shard_arg(args.shard),
    )
    if not chunks:
        print("no chunks: check OCRRAG_NS_SUFFIX and the table name")
        return 1
    print(
        f"chunks: {len(chunks)} (plain {args.plain}, table {args.table}), "
        f"documents: {len({c['document_id'] for c in chunks})}, concurrency: {args.concurrency}"
    )
    records: list[dict[str, Any]] = []
    started = time.time()
    resume = _resume_dir(args.resume)
    async with await Pipeline.build(spec, sft_rig.registry()) as pipeline:
        run = sft_runs.Run(
            "sft",
            spec,
            vars(args),
            model=spec.primary_answerer().config["model"],
            ns=chunks[0]["ns"],
            resume=resume,
        )
        if run.done:
            before = len(chunks)
            chunks = [c for c in chunks if c["chunk_id"] not in run.done]
            print(
                f"resume: {before - len(chunks)} chunks already done, {len(chunks)} left, "
                f"{len(run.done)} chunks in the run dir"
            )
        if not chunks:
            print("nothing left to do")
            run.finish({"records": 0, "chunks": 0, "resumed": True})
            return 0
        sft_cache.set_sink(run.call)
        print(f"run dir: {run.dir}")
        builder = Builder(spec, pipeline, teacher_config)
        builder.negatives_share = max(0.0, min(1.0, args.negatives_share))
        builder.run = run
        builder.titles = sft_rig.document_titles(chunks[0]["ns"])
        print(f"titles loaded: {len(builder.titles)}")
        lock = asyncio.Lock()
        semaphore = asyncio.Semaphore(args.concurrency)

        def describe(made: list[dict[str, Any]]) -> str:
            positive = next((r for r in made if r["meta"]["variant"] == "positive"), None)
            negative = next(
                (r for r in made if r["meta"]["variant"] not in ("positive", "rejected-question")),
                None,
            )
            if positive is None:
                # Not every chunk without a positive had its question rejected: a window that
                # never showed the fragment is `window-miss`, and calling both "question
                # rejected" sent me hunting a regex that was working. The line prints the
                # variants it actually wrote.
                kinds = "+".join(sorted({r["meta"]["variant"] for r in made}))
                return f"{kinds}: {made[0]['question'][:60]!r}"
            head = (
                f"pos: refused={positive['target']['refused']!s:5} "
                f"cited={positive['checks']['source_in_window']!s:5} "
                f"fact={positive['checks']['fact_in_answer']!s:5}"
            )
            if negative is None:
                return head
            return (
                head + f" | neg: {negative['meta']['variant']:9} "
                f"judge={negative['meta'].get('judge_answerable')!s:5} "
                f"refused={negative['target']['refused']!s:5}"
            )

        async def one(index: int, chunk: dict[str, Any]) -> None:
            # A transport blip is not a verdict: 36 chunks were lost in one burst to a
            # network hiccup and had to be paid for again on the next resume. The cache
            # makes the successful calls of a retried chunk free.
            for attempt in range(1, RETRIES + 1):
                try:
                    made = await builder.sample(chunk)
                    break
                except (LlmFailed, TimeoutError, OSError) as exc:
                    if attempt == RETRIES:
                        run.error(f"chunk:{chunk['chunk_id']}", exc)
                        print(
                            f"[{index}/{len(chunks)}] {chunk['chunk_id'][:8]} FAILED after "
                            f"{RETRIES} attempts: {type(exc).__name__}: {exc}"
                        )
                        return
                    print(
                        f"[{index}/{len(chunks)}] {chunk['chunk_id'][:8]} retry {attempt} "
                        f"in {RETRY_BACKOFF * attempt}s: {type(exc).__name__}: {exc}"
                    )
                    await asyncio.sleep(RETRY_BACKOFF * attempt)
                except Exception as exc:  # a failed chunk must not kill the run
                    run.error(f"chunk:{chunk['chunk_id']}", exc)
                    print(
                        f"[{index}/{len(chunks)}] {chunk['chunk_id']} FAILED "
                        f"{type(exc).__name__}: {exc}"
                    )
                    return
            # `sample` returns one record when the question guard throws the chunk away and
            # two when the chunk produced a positive and a negative: the caller must not
            # assume the shape, because an unpacking error kills the whole run (it did).
            async with lock:
                records.extend(made)
                for record in made:
                    run.record(record)
                print(
                    f"[{index}/{len(chunks)}] {time.time() - started:6.0f}s "
                    f"{chunk['kind']:5} {chunk['chunk_id'][:8]} " + describe(made)
                )

        async def guarded(index: int, chunk: dict[str, Any]) -> None:
            async with semaphore:
                try:
                    await one(index, chunk)
                except Exception as exc:  # last resort: one chunk, one lost chunk
                    run.error(f"unwrap:{chunk['chunk_id']}", exc)
                    print(
                        f"[{index}/{len(chunks)}] {chunk['chunk_id'][:8]} "
                        f"FAILED after the sample: {type(exc).__name__}: {exc}"
                    )

        await asyncio.gather(*(guarded(i, c) for i, c in enumerate(chunks, 1)))
        await builder.teacher.aclose()

    elapsed = time.time() - started
    positives = [r for r in records if r["meta"]["variant"] == "positive"]
    asked = [r for r in records if r["meta"].get("asked")]
    variants: dict[str, int] = {}
    for record in records:
        name = record["meta"]["variant"]
        variants[name] = variants.get(name, 0) + 1
    splits = {
        s: sum(1 for r in records if r["meta"]["split"] == s) for s in ("train", "val", "test")
    }
    print(
        f"\n=== {len(records)} records in {elapsed:.0f}s "
        f"({elapsed / max(1, len(chunks)):.1f}s per chunk at concurrency {args.concurrency})"
    )
    print(
        f"positive: {len(positives)}, "
        f"source cited {sum(r['checks']['source_cited'] for r in positives)}/{len(positives)}, "
        f"fact recovered {sum(r['checks']['fact_in_answer'] for r in positives)}/"
        f"{len(positives)}, refused {sum(r['target']['refused'] for r in positives)}"
    )
    print(
        f"negatives: {json.dumps(variants)}; refused as expected "
        f"{sum(1 for r in asked if r['checks'].get('refused_as_expected'))}/{len(asked)}"
    )
    print(f"split: {json.dumps(splits)}")
    cached = sft_cache.stats()
    avoided = cached["saved_prompt"] * PRICE_IN + cached["saved_completion"] * PRICE_OUT
    print(f"cache: hits {cached['hit']:.0f}, misses {cached['miss']:.0f}, avoided ${avoided:.5f}")
    total = sum(r["usd"] or 0.0 for r in records)
    unpriced = sum(1 for r in records if r["usd"] is None)
    print(
        f"tokens: prompt {builder.cost['prompt']}, completion {builder.cost['completion']}, "
        f"calls {builder.cost['calls']} ({len(records)} records)"
    )
    print(
        f"cost: ${total:.5f} reported"
        + (f", {unpriced} records not priced (flat subscription)" if unpriced else "")
    )
    run.finish(
        {
            "records": len(records),
            "chunks": len(chunks),
            "variants": variants,
            "splits": splits,
            # `None`, not 0: a run half-billed by a provider and half by a subscription has no
            # single dollar figure, and a zero would read as "free".
            "cost_usd": round(total, 6) if not unpriced else None,
            "unpriced_records": unpriced,
            "cache": cached,
        }
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="sft_build", description=__doc__.splitlines()[0])
    parser.add_argument("--plain", type=int, default=2, help="chunks without <table> markup")
    parser.add_argument("--table", type=int, default=1, help="chunks with <table> markup")
    parser.add_argument("--concurrency", type=int, default=1, help="chunks in flight")
    parser.add_argument(
        "--per-document",
        type=int,
        default=1,
        dest="per_document",
        help="chunks taken from one document before moving to the next round",
    )
    parser.add_argument(
        "--min-chars", type=int, default=400, dest="min_chars", help="shortest fragment taken"
    )
    parser.add_argument(
        "--max-chars", type=int, default=3200, dest="max_chars", help="longest fragment taken"
    )
    parser.add_argument(
        "--negatives-share",
        type=float,
        default=1.0,
        dest="negatives_share",
        help="share of chunks that also get a refusal row (0.5 halves the teacher calls)",
    )
    parser.add_argument(
        "--dataset-dir",
        default="~/.cache/ocrrag/sft/dataset",
        dest="dataset_dir",
        help="read every plain-v1*.jsonl here and skip the chunks already in them",
    )
    parser.add_argument(
        "--split",
        default="",
        help="only chunks of this document bucket: train, val or test",
    )
    parser.add_argument(
        "--shard",
        default="",
        help="i/n - build only chunk ids where hash %% n == i, so two accounts never overlap",
    )
    parser.add_argument(
        "--answerer-base-url",
        default=None,
        dest="answerer_base_url",
        help="point the primary answerer at another OpenAI endpoint (the agy shim)",
    )
    parser.add_argument(
        "--answerer-model",
        default="gemini-3.8-flash-high",
        dest="answerer_model",
        help="model name the endpoint knows; the spec is rewritten, not the plugin",
    )
    parser.add_argument(
        "--answerer-timeout",
        type=float,
        default=300.0,
        dest="answerer_timeout",
        help="seconds per answer call: a reasoning teacher takes ~30, a slow one 80",
    )
    parser.add_argument(
        "--resume",
        default=None,
        metavar="DIR|latest",
        help="append to an existing run and skip the chunks it already has",
    )
    return asyncio.run(build(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
