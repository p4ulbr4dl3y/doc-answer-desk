"""Contract check: `KuznitsaAnswerer` must satisfy `answerer@2`."""

from __future__ import annotations

import json

import httpx
from ocrrag_core import Hit, PluginDeps
from ocrrag_core.conformance import check_answerer
from ocrrag_core.ports import Answerer
from ocrrag_core.types import Chunk
from ocrrag_plugin_answerer_kuznitsa import KuznitsaAnswerer, KuznitsaSettings


def hit(chunk_id: str, text: str) -> Hit:
    return Hit(
        chunk=Chunk(id=chunk_id, document_id="d", text=text, order=0, page_from=0, page_to=0),
        score=0.8,
        score_kind="cosine",
        source="Регламент Тех дирекции.docx",
    )


def handler(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    messages = body.get("messages", [])
    system = messages[0]["content"] if messages else ""
    prompt = messages[-1]["content"] if messages else ""

    if "самодостаточные поисковые запросы" in system:
        payload = {
            "standalone_query": "сколько стоит аренда",
            "focus": "аренда стоимость срок",
            "hyde": "Срок аренды составляет 30 дней",
        }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(payload)}, "finish_reason": "stop"}]
            },
        )

    verdict = (
        {
            "decision": "answer",
            "text": "Срок составляет 30 дней согласно п. 2.1 [a1]",
            "clarify_options": [],
            "missing_topic": "",
        }
        if "[a1]" in prompt
        else {
            "decision": "escalate",
            "text": "В регламентах нет данных о стоимости аренды.",
            "clarify_options": [],
            "missing_topic": "Стоимость аренды",
        }
    )
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {"content": json.dumps(verdict, ensure_ascii=False)},
                    "finish_reason": "stop",
                }
            ]
        },
    )


def test_port_is_structural() -> None:
    assert isinstance(KuznitsaAnswerer(), Answerer)
    assert not isinstance(object(), Answerer)


async def test_kuznitsa_answerer_passes_conformance() -> None:
    found_hit = hit("tool1", "найденный факт")

    async def search_many(queries, k=None, flt=None, *, anchor=None, exclude=()):
        return [found_hit]

    plugin = KuznitsaAnswerer(transport=httpx.MockTransport(handler))
    deps = PluginDeps(search_many=search_many)
    await plugin.setup(KuznitsaSettings(base_url="http://test", model="test-model"), deps)
    try:
        await check_answerer(plugin, [hit("a1", "срок 30 дней")], seen_hits=[found_hit])
    finally:
        await plugin.aclose()
