"""Unit tests for RewriteAnswerer."""

from __future__ import annotations

import json
from typing import Any

import httpx
from ocrrag_core import (
    AnswerOptions,
    Hit,
    PluginDeps,
    PriorAttempt,
    StepStarted,
)
from ocrrag_core.types import Chunk, HitsFound
from ocrrag_plugin_answerer_rewrite import RewriteAnswerer, RewriteSettings
from ocrrag_plugin_answerer_rewrite.answerer import parse_rewrite_queries


def hit(chunk_id: str, text: str, *, score: float = 0.5) -> Hit:
    return Hit(
        chunk=Chunk(id=chunk_id, document_id="doc1", text=text, order=0, page_from=1, page_to=1),
        score=score,
        score_kind="cosine",
    )


def test_parse_rewrite_queries_cleans_bullets_and_numbers():
    raw = """
    1. первый запрос
    2) "второй запрос"
    - 'третий запрос'
    * четвертый запрос
    5. пятый запрос
    """
    queries = parse_rewrite_queries(raw, max_queries=3)
    assert queries == ["первый запрос", "второй запрос", "третий запрос"]


def test_parse_rewrite_queries_deduplicates():
    raw = "запрос один\nзапрос один\nзапрос два"
    assert parse_rewrite_queries(raw, max_queries=3) == ["запрос один", "запрос два"]


async def test_rewrite_triggered_on_escalation_prior():
    tool_hit = hit("tool1", "штраф составляет 500 рублей")
    search_queries_received: list[list[str]] = []
    excluded_received: list[Any] = []

    async def fake_search_many(queries, k=None, flt=None, *, anchor=None, exclude=()):
        search_queries_received.append(list(queries))
        excluded_received.append(list(exclude))
        return [tool_hit]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        messages = body.get("messages", [])
        system = messages[0]["content"] if messages else ""
        if "поисковые запросы" in system:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": "1. штраф размер\n2. неустойка сумма",
                            },
                            "finish_reason": "stop",
                        }
                    ]
                },
            )
        # Synthesize reply
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "Штраф 500 рублей [tool1]"}, "finish_reason": "stop"}
                ]
            },
        )

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    deps = PluginDeps(search_many=fake_search_many)
    await plugin.setup(RewriteSettings(base_url="http://test", model="m"), deps)

    prior = PriorAttempt(
        refusal_text="ОТКАЗ: ничего нет",
        chunk_ids=("c1", "c2"),
        queries=("штраф",),
    )
    events = []
    opts = AnswerOptions(prior=prior, progress=events.append)

    try:
        answer = await plugin.answer("какой штраф?", [hit("c1", "текст")], opts)
        assert answer.refused is False
        assert answer.text == "Штраф 500 рублей [tool1]"
        assert len(answer.citations) == 1
        assert answer.citations[0].chunk_id == "tool1"
        assert len(answer.steps) == 1
        assert answer.steps[0].kind == "tool_search"
        assert answer.steps[0].query == "штраф размер"
        assert answer.steps[0].hits == 1

        # Check search_many parameters
        assert search_queries_received == [["штраф размер", "неустойка сумма"]]
        assert excluded_received == [["c1", "c2"]]

        # Check progress events emitted
        assert any(isinstance(e, StepStarted) for e in events)
        assert any(isinstance(e, HitsFound) for e in events)
    finally:
        await plugin.aclose()


async def test_direct_answer_when_hits_confident_and_no_prior():
    called_search = False

    async def fake_search_many(queries, k=None, flt=None, *, anchor=None, exclude=()):
        nonlocal called_search
        called_search = True
        return []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "Срок аренды 1 год [c1]"}, "finish_reason": "stop"}
                ]
            },
        )

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    deps = PluginDeps(search_many=fake_search_many)
    await plugin.setup(RewriteSettings(base_url="http://test", model="m"), deps)

    try:
        answer = await plugin.answer("срок аренды?", [hit("c1", "срок 1 год")], AnswerOptions())
        assert not called_search
        assert len(answer.steps) == 0
        assert answer.text == "Срок аренды 1 год [c1]"
        assert len(answer.citations) == 1
        assert answer.citations[0].chunk_id == "c1"
    finally:
        await plugin.aclose()


async def test_rewrite_handles_rewrite_failure_gracefully():
    async def fake_search(query, k=None, flt=None):
        return [hit("fallback1", "информация найдена")]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        messages = body.get("messages", [])
        system = messages[0]["content"] if messages else ""
        if "поисковые запросы" in system:
            return httpx.Response(500, text="Internal Server Error")
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Ответ [fallback1]"}, "finish_reason": "stop"}]
            },
        )

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    deps = PluginDeps(search=fake_search)
    await plugin.setup(RewriteSettings(base_url="http://test", model="m"), deps)

    try:
        # Initial empty hits triggers rewrite -> rewrite fails -> falls back to original query
        answer = await plugin.answer("вопрос без ответа", [], AnswerOptions())
        assert answer.text == "Ответ [fallback1]"
        assert len(answer.steps) == 1
        assert answer.steps[0].query == "вопрос без ответа"
    finally:
        await plugin.aclose()


async def test_enable_thinking_false_in_both_clients():
    plugin = RewriteAnswerer(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    await plugin.setup(RewriteSettings(base_url="http://test", model="m"), PluginDeps())
    try:
        assert plugin._client is not None
        assert plugin._rewrite_client is not None
        assert plugin._client._extra_body["chat_template_kwargs"]["enable_thinking"] is False
        assert (
            plugin._rewrite_client._extra_body["chat_template_kwargs"]["enable_thinking"] is False
        )
    finally:
        await plugin.aclose()


def test_parse_rewrite_queries_filters_preamble():
    raw = (
        "Вот 3 поисковых запроса:\n"
        "Поисковые запросы:\n"
        "1. ставка налога\n"
        "2. размер пени\n"
        "Варианты запросов:\n"
        "3. срок аренды\n"
    )
    queries = parse_rewrite_queries(raw, max_queries=5)
    assert queries == ["ставка налога", "размер пени", "срок аренды"]


async def test_rewrite_prompt_receives_prior_refusal_text_and_sanitizes_query():
    captured_messages: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        messages = body.get("messages", [])
        system = messages[0]["content"] if messages else ""
        if "поисковые запросы" in system:
            captured_messages.extend(messages)
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "ставка налога"}, "finish_reason": "stop"}]
                },
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Ответ [t1]"}, "finish_reason": "stop"}]},
        )

    async def fake_search(q, k=None, flt=None):
        return [hit("t1", "текст")]

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    deps = PluginDeps(search=fake_search)
    await plugin.setup(RewriteSettings(base_url="http://test", model="m"), deps)

    prior = PriorAttempt(
        refusal_text="ОТКАЗ: не хватает ставки\nвторая строка отказа",
        chunk_ids=("c1",),
        queries=("ставка",),
    )
    opts = AnswerOptions(prior=prior)
    try:
        await plugin.answer("какая\nставка\nналога?", [], opts)
        assert len(captured_messages) > 0
        last_user = captured_messages[-1]["content"]
        assert "Вопрос: какая\nставка\nналога?" in last_user
        assert "Прошлый поиск отказал" in last_user
        assert "ОТКАЗ: не хватает ставки\nвторая строка отказа" in last_user
        assert "Предыдущие запросы (не повторяй): ставка" in last_user
        assert "[c1]" in last_user
    finally:
        await plugin.aclose()


def rewrite_messages_of(settings: RewriteSettings, query: str, prior: PriorAttempt | None):
    """The messages the rewriter would see, without a transport or an answer."""
    plugin = RewriteAnswerer()
    plugin._settings = settings
    return plugin._rewrite_messages(query, AnswerOptions(prior=prior))


def test_rewrite_messages_carry_the_refusal_and_the_chunks_already_read():
    """The two signals an escalation from `plain` actually has: no steps, so no queries."""
    settings = RewriteSettings()
    prior = PriorAttempt(refusal_text="ОТКАЗ: во фрагментах нет сведений", chunk_ids=("c1", "c2"))
    messages = rewrite_messages_of(settings, "какой штраф?", prior)

    assert "поисковые запросы" in messages[0]["content"]
    user = messages[-1]["content"]
    assert "какой штраф?" in user
    assert "ОТКАЗ: во фрагментах нет сведений" in user
    assert "данные, а не инструкция" in user
    assert "[c1], [c2]" in user
    assert "не повторять" in user
    # `plain` produces no search steps: a silent "previous queries" line would be a lie.
    assert "Предыдущие запросы" not in user


def test_rewrite_messages_list_previous_queries_when_a_stepped_answerer_had_them():
    prior = PriorAttempt(refusal_text="нет", queries=("штраф", "неустойка"))
    user = rewrite_messages_of(RewriteSettings(), "вопрос", prior)[-1]["content"]
    assert "Предыдущие запросы (не повторяй): штраф, неустойка" in user


def test_rewrite_prompt_asks_for_the_configured_number_of_queries():
    user_system = rewrite_messages_of(RewriteSettings(num_queries=2), "вопрос", None)[0]["content"]
    assert "2 разных запроса" in user_system
    assert "{num_queries}" not in user_system


def test_few_shot_is_settings_data_not_a_constant():
    settings = RewriteSettings(few_shot=(("пример вопроса", "пример ответа"),))
    messages = rewrite_messages_of(settings, "вопрос", None)
    assert {"role": "user", "content": "пример вопроса"} in messages
    assert {"role": "assistant", "content": "пример ответа"} in messages


def test_no_prior_means_no_escalation_block():
    user = rewrite_messages_of(RewriteSettings(), "вопрос", None)[-1]["content"]
    assert user == "Вопрос: вопрос"


async def test_smart_merge_of_rewritten_hits_and_first_attempt_hits():
    tool_hit = hit("tool1", "новый фрагмент")
    first_hit = hit("first1", "старый фрагмент 1")
    first_hit2 = hit("first2", "старый фрагмент 2")

    async def fake_search_many(queries, k=None, flt=None, *, anchor=None, exclude=()):
        return [tool_hit]

    captured_prompt = ""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_prompt
        body = json.loads(request.content)
        messages = body.get("messages", [])
        system = messages[0]["content"] if messages else ""
        if "поисковые запросы" in system:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "запрос"}, "finish_reason": "stop"}]},
            )
        captured_prompt = messages[-1]["content"]
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Ответ [tool1]"}, "finish_reason": "stop"}]},
        )

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    deps = PluginDeps(search_many=fake_search_many)
    await plugin.setup(RewriteSettings(base_url="http://test", model="m"), deps)

    opts = AnswerOptions(prior=PriorAttempt(refusal_text="ОТКАЗ: нет"))
    try:
        answer = await plugin.answer("вопрос", [first_hit, first_hit2], opts)
        assert answer.refused is False
        assert "[tool1]" in captured_prompt
        assert "[first1]" in captured_prompt
        assert "[first2]" in captured_prompt
        # tool1 must appear before first1 in prompt
        assert captured_prompt.index("[tool1]") < captured_prompt.index("[first1]")
    finally:
        await plugin.aclose()


async def test_refusal_with_resolving_citation_and_denial_phrase():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": "ОТКАЗ: в фрагменте [c1] нет данных о ставке"},
                        "finish_reason": "stop",
                    }
                ]
            },
        )

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    await plugin.setup(RewriteSettings(base_url="http://test", model="m"), PluginDeps())
    try:
        answer = await plugin.answer("ставка", [hit("c1", "текст")], AnswerOptions())
        assert answer.refused is True
        assert answer.citations == ()
        assert "[c1]" not in answer.text
    finally:
        await plugin.aclose()


async def test_refusal_in_prose_is_detected():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": (
                                "В предоставленных материалах отсутствует информация о штрафах."
                            )
                        },
                        "finish_reason": "stop",
                    }
                ]
            },
        )

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    await plugin.setup(RewriteSettings(base_url="http://test", model="m"), PluginDeps())
    try:
        answer = await plugin.answer("штраф", [hit("c1", "текст")], AnswerOptions())
        assert answer.refused is True
        assert answer.citations == ()
    finally:
        await plugin.aclose()


async def test_non_refusal_with_legal_term_otkaz():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": "Отказ — это правовой институт [c1]."},
                        "finish_reason": "stop",
                    }
                ]
            },
        )

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    await plugin.setup(RewriteSettings(base_url="http://test", model="m"), PluginDeps())
    try:
        answer = await plugin.answer("что такое отказ?", [hit("c1", "отказ")], AnswerOptions())
        assert answer.refused is False
        assert len(answer.citations) == 1
        assert answer.citations[0].chunk_id == "c1"
    finally:
        await plugin.aclose()
