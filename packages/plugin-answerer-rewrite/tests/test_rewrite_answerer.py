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
        if "эксперт по поиску" in system:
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
        if "эксперт по поиску" in system:
            return httpx.Response(500, text="Internal Server Error")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "Ответ [fallback1]"}, "finish_reason": "stop"}
                ]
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
