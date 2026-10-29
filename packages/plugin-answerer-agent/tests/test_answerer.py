"""Agent loop tests: mock chat completions and a fake search facade, no network."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from ocrrag_core import AnswerOptions, Hit, LlmFailed, PermanentError, Turn
from ocrrag_core.conformance import check_answerer
from ocrrag_core.types import Chunk
from ocrrag_plugin_answerer_agent import AgentAnswerer, AgentSettings


def hit(chunk_id: str, text: str, *, page: int = 0) -> Hit:
    return Hit(
        chunk=Chunk(
            id=chunk_id,
            document_id="d",
            text=text,
            order=0,
            page_from=page,
            page_to=page,
        ),
        score=0.5,
        score_kind="cosine",
    )


def chat_reply(
    content: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {"choices": [{"message": message}]}


def tool_call(
    arguments: dict[str, Any] | str | None = None,
    *,
    name: str = "search_documents",
    call_id: str = "c1",
) -> dict[str, Any]:
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments or {})
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": raw}}


def fake_search(results: list[Hit], calls: list[tuple[str, int | None, Any]] | None = None):
    async def search(query, k=None, flt=None):
        if calls is not None:
            calls.append((query, k, flt))
        return list(results)

    return search


async def make_plugin(
    handler,
    search,
    settings: AgentSettings | None = None,
) -> AgentAnswerer:
    plugin = AgentAnswerer(transport=httpx.MockTransport(handler))
    await plugin.setup(settings or AgentSettings(base_url="http://test"), {"search": search})
    return plugin


async def test_tool_search_returns_cited_chunks():
    initial = hit("d:1", "аренда 100")
    found = hit("d:2", "штраф 500", page=3)
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            return httpx.Response(200, json=chat_reply(tool_calls=[tool_call({"query": "штраф"})]))
        return httpx.Response(200, json=chat_reply(content="Штраф 500 [d:2]"))

    calls: list[tuple[str, int | None, Any]] = []
    plugin = await make_plugin(handler, fake_search([found], calls))
    try:
        answer = await plugin.answer("какой штраф", [initial], AnswerOptions(max_citations=5))
    finally:
        await plugin.aclose()

    assert [citation.chunk_id for citation in answer.citations] == ["d:2"]
    assert answer.citations[0].page_from == 3
    assert answer.text == "Штраф 500 [d:2]"
    assert answer.attrs["steps"] == "2", "one tool call plus one final answer"
    assert calls
    assert calls[0][0] == "штраф"
    assert bodies[0]["tools"][0]["function"]["name"] == "search_documents"
    assert bodies[1]["messages"][-1]["role"] == "tool"
    assert "[d:2]" in bodies[1]["messages"][-1]["content"]


async def test_history_is_sent_before_the_current_question():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=chat_reply(content="ok"))

    history = (
        Turn(role="user", text="прошлый вопрос"),
        Turn(role="assistant", text="прошлый ответ"),
    )
    plugin = await make_plugin(handler, fake_search([]))
    try:
        await plugin.answer("новый вопрос", [hit("d:1", "текст")], AnswerOptions(history=history))
    finally:
        await plugin.aclose()

    messages = bodies[0]["messages"]
    assert [message["role"] for message in messages] == ["system", "user", "assistant", "user"]
    assert messages[1]["content"] == "прошлый вопрос"
    assert messages[2]["content"] == "прошлый ответ"
    assert messages[3]["content"].startswith("Вопрос: новый вопрос")


async def test_answer_without_tool_cites_initial_hit():
    initial = hit("d:1", "аренда 100")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_reply(content="Аренда 100 [d:1]"))

    plugin = await make_plugin(handler, fake_search([]))
    try:
        answer = await plugin.answer("аренда", [initial], AnswerOptions())
    finally:
        await plugin.aclose()

    assert [citation.chunk_id for citation in answer.citations] == ["d:1"]
    assert answer.attrs["steps"] == "1"


async def test_max_steps_forces_final_answer_without_tools():
    found = hit("d:2", "штраф 500")
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if "tools" in body:
            return httpx.Response(200, json=chat_reply(tool_calls=[tool_call({"query": "ещё"})]))
        return httpx.Response(200, json=chat_reply(content="Итог [d:2]"))

    plugin = await make_plugin(
        handler,
        fake_search([found]),
        AgentSettings(base_url="http://test", max_steps=2),
    )
    try:
        answer = await plugin.answer("вопрос", [], AnswerOptions())
    finally:
        await plugin.aclose()

    assert len(bodies) == 3
    assert "tools" not in bodies[-1], "final call must not offer tools"
    assert [citation.chunk_id for citation in answer.citations] == ["d:2"]
    assert answer.attrs["steps"] == "2"


async def test_invalid_tool_arguments_are_returned_to_the_model():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            return httpx.Response(200, json=chat_reply(tool_calls=[tool_call({"k": 0})]))
        return httpx.Response(200, json=chat_reply(content="Не нашёл"))

    plugin = await make_plugin(handler, fake_search([]))
    try:
        answer = await plugin.answer("вопрос", [], AnswerOptions())
    finally:
        await plugin.aclose()

    tool_message = bodies[1]["messages"][-1]
    assert tool_message["role"] == "tool"
    assert "invalid tool arguments" in tool_message["content"]
    assert answer.text == "Не нашёл"


@pytest.mark.parametrize(("status", "error"), [(500, LlmFailed), (400, PermanentError)])
async def test_http_errors_are_typed(status, error):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text="boom")

    plugin = await make_plugin(handler, fake_search([]))
    try:
        with pytest.raises(error):
            await plugin.answer("вопрос", [], AnswerOptions())
    finally:
        await plugin.aclose()


async def test_setup_requires_search_facade():
    plugin = AgentAnswerer(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
    with pytest.raises(PermanentError, match="search"):
        await plugin.setup(AgentSettings(), {})


async def test_agent_passes_answerer_conformance_with_tool_citations():
    initial = hit("d:1", "аренда 100")
    found = hit("d:2", "штраф 500")

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if any(message.get("role") == "tool" for message in body["messages"]):
            return httpx.Response(200, json=chat_reply(content="Штраф 500 [d:2]"))
        return httpx.Response(200, json=chat_reply(tool_calls=[tool_call({"query": "штраф"})]))

    plugin = await make_plugin(handler, fake_search([found]))
    try:
        await check_answerer(plugin, [initial], seen_hits=[found])
    finally:
        await plugin.aclose()
