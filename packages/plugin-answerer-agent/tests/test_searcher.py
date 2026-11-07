"""Searcher mode: the loop ends on `finish_search`, and it ends with a window, not an answer.

The whole point of ADR-0070 is that the deep agent stops writing answers. So the tests here check
the three ways this can silently regress into an answerer: the stop tool is offered in answer mode
too, a stop still costs a final chat call, and the handoff reports a verdict the searcher never
gave.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from ocrrag_core import AnswerOptions, Citation, Hit, PluginDeps
from ocrrag_core.conformance import check_answerer
from ocrrag_core.types import Chunk
from ocrrag_lib_answer import JSON_INSTRUCTION
from ocrrag_lib_llm import ToolCall
from ocrrag_plugin_answerer_agent import AgentAnswerer, AgentSettings
from ocrrag_plugin_answerer_agent.answers import (
    HANDOFF_TEXT,
    REFUSAL_FALLBACK,
    parse_finish,
)
from ocrrag_plugin_answerer_agent.tools import FINISH_TOOL_NAME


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
    *,
    finish_reason: str = "stop",
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {"choices": [{"message": message, "finish_reason": finish_reason}]}


def tool_call(name: str, arguments: Any = None, call_id: str = "c1") -> dict[str, Any]:
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments or {})
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": raw}}


def search_turn(queries: list[str], call_id: str = "s1") -> httpx.Response:
    return httpx.Response(
        200,
        json=chat_reply(tool_calls=[tool_call("search_documents", {"queries": queries}, call_id)]),
    )


def finish_turn(found: bool, call_id: str = "f1") -> httpx.Response:
    return httpx.Response(
        200, json=chat_reply(tool_calls=[tool_call(FINISH_TOOL_NAME, {"found": found}, call_id)])
    )


def fake_search(results: list[Hit], calls: list[str] | None = None):
    async def search(query, k=None, flt=None):
        if calls is not None:
            calls.append(query)
        return list(results)

    return search


async def make_plugin(
    handler,
    search,
    settings: AgentSettings | None = None,
    **kwargs: Any,
):
    plugin = AgentAnswerer(transport=httpx.MockTransport(handler), **kwargs)
    await plugin.setup(
        settings or AgentSettings(base_url="http://test", mode="search"),
        PluginDeps(search=search),
    )
    return plugin


def searcher(**overrides: Any) -> AgentSettings:
    return AgentSettings(base_url="http://test", mode="search", **overrides)


async def test_the_searcher_stops_on_its_own_word_without_a_final_chat_call():
    bodies: list[dict[str, Any]] = []
    found = hit("d:2", "штраф 500", page=3)

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return search_turn(["штраф"]) if len(bodies) == 1 else finish_turn(True)

    plugin = await make_plugin(handler, fake_search([found]))
    try:
        answer = await plugin.answer("какой штраф", [hit("d:1", "аренда 100")], AnswerOptions())
    finally:
        await plugin.aclose()

    assert len(bodies) == 2, "a stop costs no extra chat call: the window is the result"
    assert [call["function"]["name"] for call in bodies[0]["tools"]] == [
        "search_documents",
        "finish_search",
    ]
    assert answer.text == HANDOFF_TEXT
    assert answer.refused is False
    assert answer.attrs["handoff"] == "found"
    assert [citation.chunk_id for citation in answer.citations] == ["d:1", "d:2"]
    assert answer.attrs["window_ids"] == "d:1,d:2"
    assert answer.attrs["window_size"] == "2"


async def test_a_searcher_that_found_nothing_refuses_and_says_so():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return search_turn(["штраф"]) if len(bodies) == 1 else finish_turn(False)

    plugin = await make_plugin(handler, fake_search([]))
    try:
        answer = await plugin.answer("какой штраф", [], AnswerOptions())
    finally:
        await plugin.aclose()

    assert answer.refused is True
    assert answer.text == REFUSAL_FALLBACK
    assert answer.attrs["handoff"] == "not-found"
    assert answer.citations == ()


async def test_running_out_of_steps_hands_the_window_over_without_a_verdict():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return search_turn([f"запрос {len(bodies)}"])

    found = hit("d:2", "штраф 500")
    plugin = await make_plugin(handler, fake_search([found]), searcher(max_steps=2))
    try:
        answer = await plugin.answer("какой штраф", [], AnswerOptions())
    finally:
        await plugin.aclose()

    assert len(bodies) == 2, "no forced-final call in search mode"
    assert answer.attrs["handoff"] == "steps"
    assert answer.attrs["steps_taken"] == "2"
    assert answer.refused is None, "the searcher never said whether the window holds the answer"
    assert answer.text == HANDOFF_TEXT


async def test_a_stalled_searcher_stops_early():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return search_turn(["один и тот же запрос"])

    plugin = await make_plugin(
        handler, fake_search([hit("d:1", "аренда 100")]), searcher(max_stalled_steps=1)
    )
    try:
        answer = await plugin.answer("какой штраф", [], AnswerOptions())
    finally:
        await plugin.aclose()

    assert answer.attrs["handoff"] == "stalled"
    assert len(bodies) == 2, "round one brought a chunk, round two brought the same one again"


async def test_answer_mode_offers_no_stop_tool():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=chat_reply(content="Штраф 500"))

    plugin = await make_plugin(handler, fake_search([]), AgentSettings(base_url="http://test"))
    try:
        answer = await plugin.answer("какой штраф", [], AnswerOptions())
    finally:
        await plugin.aclose()

    assert [call["function"]["name"] for call in bodies[0]["tools"]] == ["search_documents"]
    assert answer.text == "Штраф 500"
    assert "handoff" not in answer.attrs
    assert answer.attrs["mode"] == "answer"


async def test_the_system_prompt_is_the_searcher_one_and_has_no_verdict_instruction():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return finish_turn(True)

    plugin = await make_plugin(handler, fake_search([]), searcher(json_verdict=True))
    try:
        await plugin.answer("какой штраф", [], AnswerOptions())
    finally:
        await plugin.aclose()

    system = bodies[0]["messages"][0]["content"]
    assert system.startswith(AgentSettings(mode="search").search_prompt)
    assert "finish_search" in system
    assert "ОТКАЗ:" not in system
    assert JSON_INSTRUCTION not in system, "a searcher writes no verdict to parse"


async def test_the_prior_is_rebuilt_in_searcher_words():
    from ocrrag_core import PriorAttempt, Turn

    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return finish_turn(True)

    opts = AnswerOptions(
        prior=PriorAttempt(
            chunk_ids=("d:9", "d:8"), queries=("старый запрос",), refusal_text="нет"
        ),
        history=(
            Turn(role="user", text="какой штраф"),
            Turn(role="assistant", text="ОТКАЗ: нет данных"),
        ),
    )
    plugin = await make_plugin(handler, fake_search([]))
    try:
        await plugin.answer("какой штраф", [], opts)
    finally:
        await plugin.aclose()

    system = bodies[0]["messages"][0]["content"]
    assert "finish_search" in system
    assert "Уже показанные chunk_id (2): d:8, d:9" in system
    assert "Уже выполненные запросы: старый запрос" in system
    assert "Этот фрагмент считается проверенным" not in system
    assert "ОТКАЗ" not in system, "the searcher is not taught to refuse"


async def test_unusable_finish_arguments_do_not_end_the_loop():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            return httpx.Response(
                200,
                json=chat_reply(tool_calls=[tool_call(FINISH_TOOL_NAME, {"found": "yes"}, "f1")]),
            )
        return finish_turn(True, "f2")

    plugin = await make_plugin(handler, fake_search([]))
    try:
        answer = await plugin.answer("какой штраф", [hit("d:1", "штраф 500")], AnswerOptions())
    finally:
        await plugin.aclose()

    assert len(bodies) == 2, "a bad argument is answered with an error, not a stop"
    error = bodies[1]["messages"][-1]["content"]
    assert error.startswith("error:")
    assert "found" in error
    assert answer.attrs["handoff"] == "found"
    assert answer.attrs["tool_calls_rejected"] == "1"


def test_the_finish_parser_accepts_only_a_boolean():
    call = ToolCall(id="c", name=FINISH_TOOL_NAME, arguments='{"found": false}')
    assert parse_finish(call) == ("поиск завершён", False)
    for bad in (
        '{"found": 1}',
        '{"found": "true"}',
        "{}",
        '{"found": true, "why": "x"}',
        "не json",
    ):
        content, found = parse_finish(ToolCall(id="c", name=FINISH_TOOL_NAME, arguments=bad))
        assert found is None, bad
        assert content.startswith("error:"), bad


async def test_the_trace_records_the_mode_and_the_reason(tmp_path):
    path = tmp_path / "trace.jsonl"
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return search_turn(["штраф"]) if len(bodies) == 1 else finish_turn(True)

    plugin = await make_plugin(
        handler, fake_search([hit("d:2", "штраф 500")]), searcher(trace_path=str(path))
    )
    try:
        await plugin.answer("какой штраф", [hit("d:1", "аренда 100")], AnswerOptions())
    finally:
        await plugin.aclose()

    record = json.loads(path.read_text().strip())
    assert record["mode"] == "search"
    assert record["reason"] == "found"
    assert record["final"] is None, "the searcher wrote no final message"
    assert record["answer"]["refused"] is False
    assert record["messages"][-1]["role"] == "tool"
    assert record["messages"][-2]["tool_calls"][0]["function"]["name"] == FINISH_TOOL_NAME


async def test_the_searcher_passes_conformance():
    async def search(query, k=None, flt=None):
        return [hit("d:2", "штраф 500")]

    def handler(request: httpx.Request) -> httpx.Response:
        return finish_turn(True)

    plugin = await make_plugin(handler, search)
    try:
        await check_answerer(plugin, [hit("d:1", "аренда 100")])
    finally:
        await plugin.aclose()


async def test_handoff_citations_stop_at_the_caller_limit_while_the_window_does_not():
    def handler(request: httpx.Request) -> httpx.Response:
        return finish_turn(True)

    hits = [hit(f"d:{index}", f"фрагмент {index}") for index in range(1, 6)]
    plugin = await make_plugin(handler, fake_search([]))
    try:
        answer = await plugin.answer("какой штраф", hits, AnswerOptions(max_citations=2))
    finally:
        await plugin.aclose()

    assert [citation.chunk_id for citation in answer.citations] == ["d:1", "d:2"]
    assert answer.attrs["window_ids"] == "d:1,d:2,d:3,d:4,d:5"
    assert answer.attrs["window_size"] == "5"


@pytest.mark.parametrize("mode", ["answer", "search"])
def test_the_mode_is_a_closed_enum(mode: str):
    assert AgentSettings(mode=mode).mode == mode
    with pytest.raises(ValueError, match="mode"):
        AgentSettings(mode="finder")


def test_handoff_citations_carry_the_page():
    from ocrrag_lib_answer import citation

    fragment = citation(hit("d:2", "штраф", page=7))
    assert isinstance(fragment, Citation)
    assert fragment.page_from == 7
