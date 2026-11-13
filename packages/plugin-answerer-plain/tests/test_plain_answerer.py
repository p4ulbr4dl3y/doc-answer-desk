"""Single-shot answerer: one request, strict citations, no tools. No network."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from ocrrag_core import AnswerDelta, AnswerOptions, Citation, ConfigError, Hit, PermanentError, Turn
from ocrrag_core.types import Chunk
from ocrrag_lib_answer import JSON_INSTRUCTION
from ocrrag_plugin_answerer_plain import (
    DEFAULT_SYSTEM_PROMPT,
    PlainAnswerer,
    PlainSettings,
    default_system_prompt,
    served_system_prompt,
)
from ocrrag_plugin_answerer_plain.answerer import EMPTY_ANSWER, REPAIR_PROMPT
from ocrrag_plugin_answerer_plain.settings import _JSON_SWAPS, _require_swaps


def hit(chunk_id: str, text: str, *, page: int = 0, score: float = 0.5) -> Hit:
    return Hit(
        chunk=Chunk(
            id=chunk_id,
            document_id="d",
            text=text,
            order=0,
            page_from=page,
            page_to=page,
        ),
        score=score,
        score_kind="cosine",
    )


def chat_reply(
    content: str = "ok",
    *,
    finish_reason: str = "stop",
    prompt_tokens: int = 10,
    completion_tokens: int = 3,
) -> dict[str, Any]:
    return {
        "choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": finish_reason}
        ],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
    }


SSE_HEADERS = {"content-type": "text/event-stream"}
DONE = b"data: [DONE]\n\n"


def stream_piece(text: str | None = None, *, finish: str | None = None) -> bytes:
    payload = {
        "choices": [
            {
                "delta": {} if text is None else {"content": text},
                "finish_reason": finish,
            }
        ]
    }
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


def stream_reply(*pieces: str, finish: str = "stop") -> httpx.Response:
    body = b"".join(stream_piece(piece) for piece in pieces)
    return httpx.Response(
        200, content=body + stream_piece(finish=finish) + DONE, headers=SSE_HEADERS
    )


async def make_plugin(handler, **overrides: Any) -> PlainAnswerer:
    settings = PlainSettings(base_url="http://test", model="test-model", **overrides)
    plugin = PlainAnswerer(transport=httpx.MockTransport(handler))
    # No "search" in deps on purpose: the plain mode never searches again.
    await plugin.setup(settings, {})
    return plugin


async def test_one_request_answers_from_the_given_hits():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=chat_reply("Штраф 500 [d:2]"))

    plugin = await make_plugin(handler)
    try:
        answer = await plugin.answer(
            "какой штраф",
            [hit("d:1", "аренда 100"), hit("d:2", "штраф 500", page=3)],
            AnswerOptions(auto_citations=False),
        )
    finally:
        await plugin.aclose()

    assert answer.text == "Штраф 500 [d:2]"
    assert [citation.chunk_id for citation in answer.citations] == ["d:2"]
    assert answer.citations[0].page_from == 3
    assert answer.attrs["llm_calls"] == "1"
    assert bodies[0]["messages"][-1]["content"].count("] document=d") == 2
    assert answer.grounding == "answerer"
    assert len(bodies) == 1


async def test_the_request_offers_no_tools_at_all():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=chat_reply())

    plugin = await make_plugin(handler)
    try:
        await plugin.answer("вопрос", [hit("d:1", "текст")], AnswerOptions(auto_citations=False))
    finally:
        await plugin.aclose()

    body = bodies[0]
    assert "tools" not in body
    assert body["max_tokens"] == 400
    assert body["temperature"] == 0.0
    assert body["model"] == "test-model"


async def test_fragments_reach_the_prompt_with_id_document_and_pages():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=chat_reply())

    plugin = await make_plugin(handler)
    try:
        await plugin.answer(
            "вопрос", [hit("d:1", "аренда 100", page=2)], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    prompt = bodies[0]["messages"][-1]["content"]
    assert "[d:1] document=d pages=2-2" in prompt
    assert "аренда 100" in prompt


async def test_a_citation_for_a_chunk_that_did_not_fit_is_dropped():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=chat_reply("Штраф 500 [d:2]"))

    plugin = await make_plugin(handler, max_hits=1)
    try:
        answer = await plugin.answer(
            "вопрос",
            [hit("d:1", "аренда", score=0.9), hit("d:2", "штраф", score=0.1)],
            AnswerOptions(auto_citations=False),
        )
    finally:
        await plugin.aclose()

    assert bodies[0]["messages"][-1]["content"].count("] document=d") == 1
    assert answer.citations == ()
    assert answer.attrs["citations"] == "none"


async def test_extra_body_reaches_the_request_without_overriding_required_fields():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=chat_reply())

    plugin = await make_plugin(
        handler,
        extra_body={
            "chat_template_kwargs": {"enable_thinking": False},
            "model": "hijacked",
        },
    )
    try:
        await plugin.answer("вопрос", [hit("d:1", "текст")], AnswerOptions(auto_citations=False))
    finally:
        await plugin.aclose()

    body = bodies[0]
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["model"] == "test-model"


async def test_the_context_window_bounds_how_many_blocks_reach_the_prompt():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=chat_reply())

    hits = [hit(f"d:{index}", "текст " * 60, score=1.0 - index / 10) for index in range(8)]
    plugin = await make_plugin(handler, max_context_chars=1200)
    try:
        await plugin.answer("вопрос", hits, AnswerOptions(auto_citations=False))
    finally:
        await plugin.aclose()

    prompt = bodies[0]["messages"][-1]["content"]
    shown = prompt.count("] document=d")
    assert 0 < shown < len(hits)


async def test_refusal_sets_the_flag_and_drops_every_citation():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_reply("ОТКАЗ: нет данных о сроках."))

    plugin = await make_plugin(handler)
    try:
        answer = await plugin.answer(
            "какие сроки", [hit("d:1", "аренда")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert answer.text == "нет данных о сроках."
    assert answer.citations == ()
    assert answer.refused is True


async def test_refusal_with_a_resolving_citation_is_an_answer():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_reply("ОТКАЗ: но штраф 500 [d:1]"))

    plugin = await make_plugin(handler)
    try:
        answer = await plugin.answer(
            "какой штраф", [hit("d:1", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert answer.refused is False
    assert [citation.chunk_id for citation in answer.citations] == ["d:1"]


async def test_refusal_with_a_resolving_citation_and_denial_phrase_is_a_refusal():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_reply("ОТКАЗ: в фрагменте [d:1] нет данных о ставке"))

    plugin = await make_plugin(handler)
    try:
        answer = await plugin.answer(
            "какая ставка", [hit("d:1", "только штрафы")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert answer.refused is True
    assert answer.citations == ()
    assert "[d:1]" not in answer.text


async def test_prose_denial_without_citations_is_a_refusal():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json=chat_reply("В предоставленных материалах нет сведений о ставке.")
        )

    plugin = await make_plugin(handler)
    try:
        answer = await plugin.answer(
            "какая ставка", [hit("d:1", "только штрафы")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert answer.refused is True
    assert answer.citations == ()


async def test_empty_hits_are_shown_as_empty_and_still_answered():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=chat_reply("ОТКАЗ: фрагментов нет."))

    plugin = await make_plugin(handler)
    try:
        answer = await plugin.answer("вопрос", [], AnswerOptions(auto_citations=False))
    finally:
        await plugin.aclose()

    assert "(пусто)" in bodies[0]["messages"][-1]["content"]
    assert answer.text.startswith("фрагментов нет.")
    assert answer.refused is True


async def test_truncated_answer_gets_one_repair_call():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            return httpx.Response(200, json=chat_reply("Штраф", finish_reason="length"))
        return httpx.Response(200, json=chat_reply("Штраф 500 [d:1]"))

    plugin = await make_plugin(handler)
    try:
        answer = await plugin.answer(
            "какой штраф", [hit("d:1", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert len(bodies) == 2
    assert bodies[1]["messages"][-1]["content"] == REPAIR_PROMPT
    assert bodies[1]["max_tokens"] > bodies[0]["max_tokens"]
    assert answer.text == "Штраф 500 [d:1]"
    assert answer.attrs["llm_calls"] == "2"
    assert answer.truncated is False


async def test_truncated_answer_without_repair_is_marked():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_reply("Штраф", finish_reason="length"))

    plugin = await make_plugin(handler, repair_truncated=False)
    try:
        answer = await plugin.answer(
            "какой штраф", [hit("d:1", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    # The marker left the sentence a person reads (ADR-0078): the fact is the typed flag,
    # the trace is `attrs`, and the text ends where the model stopped.
    assert "обрезан" not in answer.text
    assert answer.truncated is True
    assert answer.attrs["truncation"] == "marker"
    assert answer.attrs["llm_calls"] == "1"


async def test_context_overflow_drops_history_and_retries_once():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            return httpx.Response(
                400, json={"error": "the request exceeds the available context size"}
            )
        return httpx.Response(200, json=chat_reply("Ответ [d:1]"))

    plugin = await make_plugin(handler)
    history = (
        Turn(role="user", text="прошлый вопрос"),
        Turn(role="assistant", text="прошлый ответ"),
    )
    try:
        answer = await plugin.answer(
            "вопрос", [hit("d:1", "текст")], AnswerOptions(auto_citations=False, history=history)
        )
    finally:
        await plugin.aclose()

    assert len(bodies) == 2
    assert len(bodies[0]["messages"]) == 4
    assert [message["role"] for message in bodies[1]["messages"]] == ["system", "user"]
    assert answer.attrs["context_overflow"] == "true"
    assert answer.attrs["llm_calls"] == "2"
    assert answer.text == "Ответ [d:1]"


async def test_overflow_without_history_is_permanent():
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return httpx.Response(400, json={"error": "the request exceeds the available context size"})

    plugin = await make_plugin(handler)
    try:
        with pytest.raises(PermanentError):
            await plugin.answer(
                "вопрос", [hit("d:1", "текст")], AnswerOptions(auto_citations=False)
            )
    finally:
        await plugin.aclose()

    assert len(calls) == 1


async def test_history_is_sent_and_its_citations_resolve():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=chat_reply("Как раньше [old]"))

    earlier = Citation(document_id="d", chunk_id="old", page_from=1, page_to=1, snippet="s")
    history = (Turn(role="assistant", text="ответ [old]", citations=(earlier,)),)
    plugin = await make_plugin(handler)
    try:
        answer = await plugin.answer(
            "повтори", [hit("d:1", "текст")], AnswerOptions(auto_citations=False, history=history)
        )
    finally:
        await plugin.aclose()

    assert [message["role"] for message in bodies[0]["messages"]] == [
        "system",
        "assistant",
        "user",
    ]
    assert answer.citations == (earlier,)
    assert answer.attrs["history_citations"] == "1"


async def test_a_textual_tool_call_is_stripped_from_the_answer():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json=chat_reply('Ответ [d:1]\n<tool_call>{"name": "search"}</tool_call>')
        )

    plugin = await make_plugin(handler)
    try:
        answer = await plugin.answer(
            "вопрос", [hit("d:1", "текст")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert answer.text == "Ответ [d:1]"
    assert answer.attrs["tool_markup"] == "stripped"


async def test_an_empty_completion_still_returns_text():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_reply(""))

    plugin = await make_plugin(handler)
    try:
        answer = await plugin.answer(
            "вопрос", [hit("d:1", "текст")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert answer.text == EMPTY_ANSWER


async def test_trace_records_what_the_model_saw(tmp_path):
    path = tmp_path / "trace.jsonl"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_reply("Ответ [d:1]"))

    plugin = await make_plugin(handler, trace_path=str(path))
    try:
        await plugin.answer("вопрос", [hit("d:1", "текст")], AnswerOptions(auto_citations=False))
    finally:
        await plugin.aclose()

    record = json.loads(path.read_text(encoding="utf-8").strip())
    assert record["query"] == "вопрос"
    assert record["model"] == "test-model"
    assert record["seen_chunk_ids"] == ["d:1"]
    assert record["answer"]["text"] == "Ответ [d:1]"
    assert record["answer"]["citations"] == ["d:1"]
    assert record["final"]["finish_reason"] == "stop"


async def test_settings_reject_multiline_headers():
    with pytest.raises(ValueError, match="line breaks"):
        PlainSettings(headers={"X-Test": "a\nb"})


async def test_a_listener_sees_the_text_as_the_model_writes_it():
    """`progress` is the only switch: the same plugin still answers in one JSON body."""
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return stream_reply("Штраф ", "500 [d:2]")

    seen: list[Any] = []
    plugin = await make_plugin(handler)
    try:
        answer = await plugin.answer(
            "какой штраф",
            [hit("d:2", "штраф 500", page=3)],
            AnswerOptions(auto_citations=False, progress=seen.append),
        )
    finally:
        await plugin.aclose()

    deltas = [event.text for event in seen if isinstance(event, AnswerDelta)]
    assert deltas == ["Штраф ", "500 [d:2]"]
    assert "".join(deltas) == answer.text
    assert bodies[0]["stream"] is True
    assert bodies[0]["stream_options"] == {"include_usage": True}


async def test_a_repair_after_streaming_is_delivered_as_the_whole_answer():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        if bodies[-1].get("stream"):
            return stream_reply("Штраф 500 [d:2]", finish="length")
        return httpx.Response(200, json=chat_reply("Штраф 500 [d:2]."))

    seen: list[Any] = []
    plugin = await make_plugin(handler)
    try:
        answer = await plugin.answer(
            "штраф",
            [hit("d:2", "штраф 500")],
            AnswerOptions(auto_citations=False, progress=seen.append),
        )
    finally:
        await plugin.aclose()

    deltas = [event.text for event in seen if isinstance(event, AnswerDelta)]
    assert deltas == ["Штраф 500 [d:2]"], "the repair is not appended as a second beginning"
    assert answer.text == "Штраф 500 [d:2]."
    assert bodies[1].get("stream") is None, "the repair call is blocking"


async def test_json_verdict_answers_without_the_text_marker():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        payload = {"answer": "Штраф 500 [d:2]", "refusal": False}
        return httpx.Response(200, json=chat_reply(json.dumps(payload, ensure_ascii=False)))

    plugin = await make_plugin(handler, json_verdict=True)
    try:
        answer = await plugin.answer(
            "какой штраф",
            [hit("d:2", "штраф 500")],
            AnswerOptions(auto_citations=False),
        )
    finally:
        await plugin.aclose()

    assert answer.text == "Штраф 500 [d:2]"
    assert [citation.chunk_id for citation in answer.citations] == ["d:2"]
    assert answer.refused is False
    assert "Формат ответа: один JSON-объект" in bodies[0]["messages"][0]["content"]


async def test_the_grammar_asks_for_exactly_the_keys_the_parser_reads():
    """A schema and a parser that disagree is a prompt and a target that disagree, one layer down.

    Measured on the adapter trained on prose targets: 0 of 12 replies were a verdict without the
    grammar, 11 of 12 with it. The shape stops depending on what the model learned - which is why
    the schema lives next to `parse_verdict` and this test compares them.
    """
    from ocrrag_lib_answer import JSON_SCHEMA, parse_verdict

    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        schema = body["response_format"]["json_schema"]["schema"]
        # Build a reply that satisfies the schema by construction: every required key, typed as the
        # schema says, and nothing else.
        payload = {
            "answer": "Штраф 500 [d:2]"
            if schema["properties"]["answer"]["type"] == "string"
            else "",
            "refusal": schema["properties"]["refusal"]["type"] != "boolean",
        }
        return httpx.Response(200, json=chat_reply(json.dumps(payload, ensure_ascii=False)))

    plugin = await make_plugin(handler, json_verdict=True, json_schema=True)
    try:
        answer = await plugin.answer(
            "какой штраф", [hit("d:2", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    sent = bodies[0]["response_format"]
    assert sent["type"] == "json_schema"
    assert sent["json_schema"]["schema"] == JSON_SCHEMA
    assert list(JSON_SCHEMA["properties"].keys()) == ["refusal", "answer"]
    assert JSON_SCHEMA["required"] == ["refusal", "answer"]
    assert parse_verdict(json.dumps({"refusal": False, "answer": answer.text})) == (
        "Штраф 500 [d:2]",
        False,
    )
    assert answer.refused is False


async def test_json_thinking_sends_thinking_schema():
    from ocrrag_lib_answer import JSON_SCHEMA_THINKING

    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        payload = {
            "thinking": "В документе есть факт",
            "refusal": False,
            "answer": "Штраф 500 [d:2]",
        }
        return httpx.Response(200, json=chat_reply(json.dumps(payload, ensure_ascii=False)))

    plugin = await make_plugin(handler, json_thinking=True, json_schema=True)
    try:
        answer = await plugin.answer(
            "какой штраф", [hit("d:2", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    sent = bodies[0]["response_format"]
    assert sent["type"] == "json_schema"
    assert sent["json_schema"]["schema"] == JSON_SCHEMA_THINKING
    assert list(JSON_SCHEMA_THINKING["properties"].keys()) == ["thinking", "refusal", "answer"]
    assert answer.refused is False
    assert answer.text == "Штраф 500 [d:2]"


async def test_the_grammar_is_off_unless_asked_for():
    # A provider that cannot speak grammars must not be sent one: the deepseek stand reads the
    # verdict from the text, and a 400 from the provider is not a refusal.
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        payload = {"answer": "Штраф 500 [d:2]", "refusal": False}
        return httpx.Response(200, json=chat_reply(json.dumps(payload, ensure_ascii=False)))

    plugin = await make_plugin(handler, json_verdict=True)
    try:
        await plugin.answer(
            "какой штраф", [hit("d:2", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert "response_format" not in bodies[0]


async def test_an_explicit_schema_in_extra_body_wins_over_the_builtin_one():
    # `extra_body` is the escape hatch for a provider whose schema differs; a typed field quietly
    # overriding an explicit body is the same disease as a prompt and a target disagreeing.
    bodies: list[dict[str, Any]] = []
    custom = {"type": "json_object"}

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        payload = {"answer": "Штраф 500 [d:2]", "refusal": False}
        return httpx.Response(200, json=chat_reply(json.dumps(payload, ensure_ascii=False)))

    plugin = await make_plugin(
        handler, json_verdict=True, json_schema=True, extra_body={"response_format": custom}
    )
    try:
        await plugin.answer(
            "какой штраф", [hit("d:2", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert bodies[0]["response_format"] == custom


async def test_json_verdict_refusal_drops_citations_the_model_still_quoted():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = {
            "answer": "ОТКАЗ: во фрагментах нет данных о сроках, есть только штраф [d:2]",
            "refusal": True,
        }
        return httpx.Response(200, json=chat_reply(json.dumps(payload, ensure_ascii=False)))

    plugin = await make_plugin(handler, json_verdict=True)
    try:
        answer = await plugin.answer(
            "какой срок", [hit("d:2", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert answer.refused is True
    assert answer.citations == (), "a refusal must not carry the chunk it quoted"
    assert answer.text == ("во фрагментах нет данных о сроках, есть только штраф"), (
        "the marker goes with the citation: an id the reader cannot open is noise"
    )


async def test_json_verdict_falls_back_to_the_marker_when_the_provider_ignores_the_schema():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_reply("ОТКАЗ: нет данных о сроках."))

    plugin = await make_plugin(handler, json_verdict=True)
    try:
        answer = await plugin.answer(
            "какой срок", [hit("d:2", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert answer.refused is True
    assert answer.citations == ()


async def test_a_provider_that_withdraws_the_schema_still_answers_as_text():
    """The provider answered "This response_format type is unavailable now" for ~1 in 30.

    Every such request was a failed answer with no fallback: the schema lives in
    `extra_body`, so the retry needs a second client, and the marker path does the rest.
    """
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        if "response_format" in bodies[-1]:
            return httpx.Response(
                400, json={"error": {"message": "This response_format type is unavailable now"}}
            )
        return httpx.Response(200, json=chat_reply("ОТКАЗ: нет данных о сроках."))

    plugin = await make_plugin(
        handler, json_verdict=True, extra_body={"response_format": {"type": "json_schema"}}
    )
    try:
        answer = await plugin.answer(
            "какой срок", [hit("d:2", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert len(bodies) == 2, "one rejected call, one retry"
    assert "response_format" in bodies[0]
    assert "response_format" not in bodies[1], "the retry must not repeat the rejected field"
    assert answer.refused is True
    assert answer.citations == ()
    assert answer.attrs["verdict"] == "text-fallback"


async def test_json_verdict_mode_does_not_stream_raw_json():
    seen: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = {"answer": "Штраф 500 [d:2]", "refusal": False}
        assert request.content
        assert b'"stream"' not in request.content, "structured replies are not streamed"
        return httpx.Response(200, json=chat_reply(json.dumps(payload, ensure_ascii=False)))

    plugin = await make_plugin(handler, json_verdict=True)
    try:
        answer = await plugin.answer(
            "штраф",
            [hit("d:2", "штраф 500")],
            AnswerOptions(auto_citations=False, progress=seen.append),
        )
    finally:
        await plugin.aclose()

    assert answer.text == "Штраф 500 [d:2]"
    assert [event for event in seen if isinstance(event, AnswerDelta)] == []


async def test_json_verdict_mode_still_reports_its_steps():
    """Structured replies cannot stream text, so the steps are the only sign of life.

    A turn that announced nothing kept the stage list on its first row for the whole model
    call, and a slow answer read as a dead one.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        payload = {"answer": "Штраф 500 [d:2]", "refusal": False}
        return httpx.Response(200, json=chat_reply(json.dumps(payload, ensure_ascii=False)))

    seen: list[Any] = []
    plugin = await make_plugin(handler, json_verdict=True)
    try:
        await plugin.answer(
            "какой штраф",
            [hit("d:2", "штраф 500", page=3)],
            AnswerOptions(auto_citations=False, progress=seen.append),
        )
    finally:
        await plugin.aclose()

    kinds = [(type(event).__name__, getattr(event, "kind", None)) for event in seen]
    assert kinds == [
        ("StepStarted", "retrieve"),
        ("HitsFound", "retrieve"),
        ("StepStarted", "generate"),
    ]
    found = seen[1]
    assert [citation.chunk_id for citation in found.hits] == ["d:2"]


def test_text_mode_prompt_keeps_the_marker_and_json_mode_drops_it():
    """The prompt must match the mode that is served, not merely be a good prompt.

    A marker the schema ignores is not harmless: a model trained on instructions that promise
    `ОТКАЗ:` while the target says "refusal": true learns to satisfy the sentence the reader
    never sees. So the two variants differ exactly in the refusal wording.
    """
    text = default_system_prompt(json_verdict=False)
    structured = default_system_prompt(json_verdict=True)

    assert text == DEFAULT_SYSTEM_PROMPT
    assert "ОТКАЗ:" in text
    assert "refusal" not in text
    assert "ОТКАЗ" not in structured
    assert '"refusal": true' in structured
    assert "Как заполнять refusal" in structured
    # The rules themselves are shared: only the refusal part may differ.
    assert structured.count("Каждый факт подкрепляй id фрагмента") == 1
    assert structured.count("Таблицу читай по заголовкам") == 1


def test_empty_system_prompt_means_the_default_for_the_served_mode():
    assert PlainSettings().system_prompt == ""
    assert PlainSettings(json_verdict=True).system_prompt == ""


def test_a_lost_prompt_fragment_is_a_config_error():
    """The import-time check that the json variant is derivable must fail with a typed error."""
    _require_swaps(DEFAULT_SYSTEM_PROMPT, _JSON_SWAPS)

    with pytest.raises(ConfigError, match="lost a fragment"):
        _require_swaps("prompt without the refusal fragments", _JSON_SWAPS)


def test_served_system_prompt_is_what_the_builder_asks_for():
    """One function owns the decision, so a dataset cannot be built on a prompt we do not send.

    The regression that motivated this: the builder rebuilt the system message from its own spec
    key, the key was missing, and 1356 paid answers were produced with no rules at all. Whoever
    needs the prompt now asks the plugin, and the answer is non-empty by construction.
    """
    text_mode = served_system_prompt(PlainSettings())
    structured = served_system_prompt(PlainSettings(json_verdict=True))

    assert text_mode == DEFAULT_SYSTEM_PROMPT
    assert structured.startswith(default_system_prompt(json_verdict=True))
    assert structured.endswith(JSON_INSTRUCTION)
    assert "ОТКАЗ" not in structured


async def test_thinking_off_runs_single_fast_pass():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=chat_reply("Штраф 500 [d:1]"))

    plugin = await make_plugin(handler, thinking="off")
    try:
        answer = await plugin.answer(
            "какой штраф", [hit("d:1", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert len(bodies) == 1
    assert "response_format" not in bodies[0]
    assert answer.text == "Штраф 500 [d:1]"
    assert answer.attrs["thinking"] == "off"
    assert answer.attrs["llm_calls"] == "1"


async def test_thinking_on_runs_single_thinking_pass():
    from ocrrag_lib_answer import JSON_SCHEMA_THINKING

    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        payload = {
            "thinking": "Факт найден в фрагменте d:1",
            "refusal": False,
            "answer": "Штраф 500 [d:1]",
        }
        return httpx.Response(200, json=chat_reply(json.dumps(payload, ensure_ascii=False)))

    plugin = await make_plugin(handler, thinking="on")
    try:
        answer = await plugin.answer(
            "какой штраф", [hit("d:1", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert len(bodies) == 1
    assert bodies[0]["response_format"]["json_schema"]["schema"] == JSON_SCHEMA_THINKING
    assert answer.text == "Штраф 500 [d:1]"
    assert answer.attrs["thinking"] == "on"
    assert answer.attrs["llm_calls"] == "1"


async def test_thinking_auto_skips_second_pass_on_clean_answer():
    from ocrrag_lib_answer import JSON_SCHEMA

    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        payload = {
            "refusal": False,
            "answer": "Штраф 500 [d:1]",
        }
        return httpx.Response(200, json=chat_reply(json.dumps(payload, ensure_ascii=False)))

    plugin = await make_plugin(handler, thinking="auto")
    try:
        answer = await plugin.answer(
            "какой штраф", [hit("d:1", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert len(bodies) == 1
    assert bodies[0]["response_format"]["json_schema"]["schema"] == JSON_SCHEMA
    assert answer.text == "Штраф 500 [d:1]"
    assert [c.chunk_id for c in answer.citations] == ["d:1"]
    assert answer.attrs["thinking"] == "auto:direct"
    assert answer.attrs["thinking_pass"] == "direct"
    assert answer.attrs["llm_calls"] == "1"


async def test_thinking_auto_escalates_on_refusal_and_recovers():
    from ocrrag_lib_answer import JSON_SCHEMA, JSON_SCHEMA_THINKING

    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            payload = {"refusal": True, "answer": "ОТКАЗ: во фрагментах нет данных"}
            return httpx.Response(200, json=chat_reply(json.dumps(payload, ensure_ascii=False)))
        payload = {
            "thinking": "При детальном анализе фрагмента d:1 факт штрафа подтверждается",
            "refusal": False,
            "answer": "Штраф 500 [d:1]",
        }
        return httpx.Response(200, json=chat_reply(json.dumps(payload, ensure_ascii=False)))

    plugin = await make_plugin(handler, thinking="auto")
    try:
        answer = await plugin.answer(
            "какой штраф", [hit("d:1", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert len(bodies) == 2
    assert bodies[0]["response_format"]["json_schema"]["schema"] == JSON_SCHEMA
    assert bodies[1]["response_format"]["json_schema"]["schema"] == JSON_SCHEMA_THINKING
    assert bodies[1]["max_tokens"] >= 800
    assert answer.text == "Штраф 500 [d:1]"
    assert answer.refused is False
    assert [c.chunk_id for c in answer.citations] == ["d:1"]
    assert answer.attrs["thinking"] == "auto:escalated"
    assert answer.attrs["thinking_pass"] == "escalated"
    assert answer.attrs["llm_calls"] == "2"


async def test_thinking_auto_repairs_an_unquoted_answer_without_a_second_pass():
    from ocrrag_lib_answer import JSON_SCHEMA

    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            payload = {"refusal": False, "answer": "Штраф 500"}
            return httpx.Response(200, json=chat_reply(json.dumps(payload, ensure_ascii=False)))
        payload = {
            "thinking": "Фрагмент d:1 подтверждает сумму штрафа 500",
            "refusal": False,
            "answer": "Штраф 500 [d:1]",
        }
        return httpx.Response(200, json=chat_reply(json.dumps(payload, ensure_ascii=False)))

    plugin = await make_plugin(handler, thinking="auto")
    try:
        answer = await plugin.answer(
            "какой штраф", [hit("d:1", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()

    assert len(bodies) == 1
    assert bodies[0]["response_format"]["json_schema"]["schema"] == JSON_SCHEMA
    assert answer.text == "Штраф 500 [d:1]"
    assert answer.refused is False
    assert [c.chunk_id for c in answer.citations] == ["d:1"]
    assert answer.attrs["thinking"] == "auto:direct"
    assert answer.attrs["thinking_pass"] == "direct"
    assert answer.attrs["llm_calls"] == "1"


def test_json_thinking_legacy_flag_maps_to_thinking_on():
    settings = PlainSettings(json_thinking=True)
    assert settings.thinking == "on"
    assert settings.json_thinking is True


def test_thinking_on_enables_json_thinking():
    settings = PlainSettings(thinking="on")
    assert settings.thinking == "on"
    assert settings.json_thinking is True
