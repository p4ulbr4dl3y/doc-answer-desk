"""Contract check: the plain answerer must satisfy `answerer@1`, not just look like it."""

from __future__ import annotations

import json

import httpx
from ocrrag_core import Hit
from ocrrag_core.conformance import check_answerer
from ocrrag_core.ports import Answerer
from ocrrag_core.types import Chunk
from ocrrag_plugin_answerer_plain import PlainAnswerer, PlainSettings


def hit(chunk_id: str, text: str) -> Hit:
    return Hit(
        chunk=Chunk(id=chunk_id, document_id="d", text=text, order=0, page_from=0, page_to=0),
        score=0.5,
        score_kind="cosine",
    )


def handler(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    prompt = body["messages"][-1]["content"]
    # Cite the fragment only when one was shown; an empty window must stay uncited.
    content = "Срок 30 дней [a1]" if "[a1]" in prompt else "ОТКАЗ: фрагментов нет."
    return httpx.Response(
        200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
    )


def test_port_is_structural():
    assert isinstance(PlainAnswerer(), Answerer)
    assert not isinstance(object(), Answerer)


async def test_plain_answerer_passes_the_answerer_conformance_suite():
    plugin = PlainAnswerer(transport=httpx.MockTransport(handler))
    await plugin.setup(PlainSettings(base_url="http://test", model="test-model"), {})
    try:
        await check_answerer(plugin, [hit("a1", "срок 30 дней")])
    finally:
        await plugin.aclose()
