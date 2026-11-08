"""Contract check: the rewrite answerer must satisfy `answerer@2`."""

from __future__ import annotations

import json

import httpx
from ocrrag_core import Hit, PluginDeps
from ocrrag_core.conformance import check_answerer
from ocrrag_core.ports import Answerer
from ocrrag_core.types import Chunk
from ocrrag_plugin_answerer_rewrite import RewriteAnswerer, RewriteSettings


def hit(chunk_id: str, text: str) -> Hit:
    return Hit(
        chunk=Chunk(id=chunk_id, document_id="d", text=text, order=0, page_from=0, page_to=0),
        score=0.5,
        score_kind="cosine",
    )


def handler(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    messages = body.get("messages", [])
    system = messages[0]["content"] if messages else ""
    prompt = messages[-1]["content"] if messages else ""

    if "эксперт по поиску" in system:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": "аренда стоимость\nцена аренды"},
                        "finish_reason": "stop",
                    }
                ]
            },
        )

    content = "Срок 30 дней [a1]" if "[a1]" in prompt else "ОТКАЗ: фрагментов нет."
    return httpx.Response(
        200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
    )


def test_port_is_structural():
    assert isinstance(RewriteAnswerer(), Answerer)
    assert not isinstance(object(), Answerer)


async def test_rewrite_answerer_passes_conformance():
    found_hit = hit("tool1", "найденный факт")

    async def search_many(queries, k=None, flt=None, *, anchor=None, exclude=()):
        return [found_hit]

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    deps = PluginDeps(search_many=search_many)
    await plugin.setup(RewriteSettings(base_url="http://test", model="test-model"), deps)
    try:
        await check_answerer(plugin, [hit("a1", "срок 30 дней")], seen_hits=[found_hit])
    finally:
        await plugin.aclose()
