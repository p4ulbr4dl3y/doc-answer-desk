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
)
from ocrrag_core.types import Chunk
from ocrrag_plugin_answerer_rewrite import RewriteAnswerer, RewriteSettings
from ocrrag_plugin_answerer_rewrite._chat import REFUSAL_FALLBACK, TRUNCATED_MARKER
from ocrrag_plugin_answerer_rewrite.answerer import parse_rewrite_queries


def hit(chunk_id: str, text: str, *, score: float = 0.5) -> Hit:
    return Hit(
        chunk=Chunk(id=chunk_id, document_id="doc1", text=text, order=0, page_from=1, page_to=1),
        score=score,
        score_kind="cosine",
    )


def test_parse_rewrite_queries_refuses_prose():
    """A reply that is not the asked-for object yields nothing, not guessed query lines."""
    raw = """
    1. первый запрос
    2) "второй запрос"
    - 'третий запрос'
    Вот 3 поисковых запроса:
    """
    assert parse_rewrite_queries(raw, max_queries=3) == []


def test_parse_rewrite_queries_reads_queries_list_and_deduplicates():
    raw = json.dumps({"queries": ["запрос один", "запрос один", "запрос два"]})
    assert parse_rewrite_queries(raw, max_queries=3) == ["запрос один", "запрос два"]


def test_parse_rewrite_queries_tolerates_fence_and_think_block():
    raw = 'думаю\n</think>\n```json\n{"focus": "план 2014", "hyde": "предусмотрено планом"}\n```'
    assert parse_rewrite_queries(raw, max_queries=3) == ["план 2014", "предусмотрено планом"]


def test_parse_rewrite_queries_json_dual_aspect():
    raw = json.dumps(
        {
            "focus": "план 2014 код строки 29 телекоммуникации",
            "hyde": "На эксплуатацию средств телекоммуникаций код строки 29 предусмотрено",
        }
    )
    queries = parse_rewrite_queries(raw, max_queries=3)
    assert queries == [
        "план 2014 код строки 29 телекоммуникации",
        "На эксплуатацию средств телекоммуникаций код строки 29 предусмотрено",
    ]


def test_parse_rewrite_queries_json_respects_max_queries():
    raw = json.dumps(
        {
            "focus": "план 2014 код строки 29",
            "hyde": "На эксплуатацию средств предусмотрено",
        }
    )
    assert parse_rewrite_queries(raw, max_queries=1) == ["план 2014 код строки 29"]


def test_parse_rewrite_queries_json_markdown_wrapped():
    raw = (
        "<think>размышления</think>\n"
        "```json\n"
        '{"focus": "штраф размер", "hyde": "Размер штрафа составляет 500 рублей"}\n'
        "```"
    )
    assert parse_rewrite_queries(raw, max_queries=2) == [
        "штраф размер",
        "Размер штрафа составляет 500 рублей",
    ]


def test_parse_rewrite_queries_json_queries_field():
    raw = json.dumps({"queries": ["запрос один", "запрос два"]})
    assert parse_rewrite_queries(raw, max_queries=2) == ["запрос один", "запрос два"]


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


def test_rewrite_prompt_formats_num_queries_when_custom_template():
    custom = "Сделай {num_queries} разных запроса."
    user_system = rewrite_messages_of(
        RewriteSettings(rewrite_prompt=custom, num_queries=2), "вопрос", None
    )[0]["content"]
    assert "2 разных запроса" in user_system
    assert "{num_queries}" not in user_system


def test_default_rewrite_prompt_and_few_shot():
    from ocrrag_plugin_answerer_rewrite.settings import (
        DEFAULT_REWRITE_FEW_SHOT,
        DEFAULT_REWRITE_PROMPT,
    )

    assert "focus" in DEFAULT_REWRITE_PROMPT
    assert "hyde" in DEFAULT_REWRITE_PROMPT
    assert "поисковые запросы" in DEFAULT_REWRITE_PROMPT
    for _q, ans in DEFAULT_REWRITE_FEW_SHOT:
        parsed = json.loads(ans)
        assert "focus" in parsed
        assert "hyde" in parsed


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
        assert answer.refused is None
        assert "[tool1]" in captured_prompt
        assert "[first1]" in captured_prompt
        assert "[first2]" in captured_prompt
        # tool1 must appear before first1 in prompt
        assert captured_prompt.index("[tool1]") < captured_prompt.index("[first1]")
    finally:
        await plugin.aclose()


async def test_a_prose_refusal_marker_is_answered_verbatim():
    """`ОТКАЗ:` in the prose is text the model wrote, not a verdict the answerer parses."""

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
        assert answer.refused is None
        assert answer.text == "ОТКАЗ: в фрагменте [c1] нет данных о ставке"
        assert [c.chunk_id for c in answer.citations] == ["c1"]
    finally:
        await plugin.aclose()


async def test_a_denial_phrased_answer_is_not_flipped_to_a_refusal():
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
        assert answer.refused is None, "the prose denies, but no verdict was given"
        assert answer.text == "В предоставленных материалах отсутствует информация о штрафах."
        assert answer.citations == ()
    finally:
        await plugin.aclose()


async def test_a_legal_term_otkaz_is_answered_with_its_citation():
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
        assert answer.refused is None
        assert len(answer.citations) == 1
        assert answer.citations[0].chunk_id == "c1"
    finally:
        await plugin.aclose()


async def test_rewrite_client_receives_response_format_by_default():
    from ocrrag_plugin_answerer_rewrite.settings import DUAL_REWRITE_SCHEMA

    plugin = RewriteAnswerer(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    await plugin.setup(RewriteSettings(base_url="http://test", model="m"), PluginDeps())
    try:
        assert plugin._rewrite_client is not None
        assert "response_format" in plugin._rewrite_client._extra_body
        assert plugin._rewrite_client._extra_body["response_format"] == DUAL_REWRITE_SCHEMA
    finally:
        await plugin.aclose()


async def test_rewrite_client_response_format_can_be_disabled():
    plugin = RewriteAnswerer(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    await plugin.setup(
        RewriteSettings(base_url="http://test", model="m", rewrite_json_schema=False),
        PluginDeps(),
    )
    try:
        assert plugin._rewrite_client is not None
        assert "response_format" not in plugin._rewrite_client._extra_body
    finally:
        await plugin.aclose()


async def test_rewrite_with_json_response_format_over_wire():
    from ocrrag_plugin_answerer_rewrite.settings import DUAL_REWRITE_SCHEMA

    captured_requests: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured_requests.append(body)
        messages = body.get("messages", [])
        system = messages[0]["content"] if messages else ""
        if "поисковые запросы" in system:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "focus": "размер пени",
                                        "hyde": "Пеня составляет 500 рублей",
                                    }
                                )
                            },
                            "finish_reason": "stop",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "Пеня 500 рублей [t1]"}, "finish_reason": "stop"}
                ]
            },
        )

    search_queries: list[str] = []

    async def fake_search_many(queries, k=None, flt=None, *, anchor=None, exclude=()):
        search_queries.extend(queries)
        return [hit("t1", "пеня 500 рублей")]

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    deps = PluginDeps(search_many=fake_search_many)
    await plugin.setup(RewriteSettings(base_url="http://test", model="m"), deps)
    try:
        ans = await plugin.answer("размер пени?", [], AnswerOptions())
        assert ans.refused is None
        assert ans.text == "Пеня 500 рублей [t1]"
        assert captured_requests[0]["response_format"] == DUAL_REWRITE_SCHEMA
        assert search_queries == ["размер пени", "Пеня составляет 500 рублей"]
    finally:
        await plugin.aclose()


def verdict_reply(payload: dict[str, Any], *, finish_reason: str = "stop") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {"content": json.dumps(payload, ensure_ascii=False)},
                    "finish_reason": finish_reason,
                }
            ]
        },
    )


async def test_json_verdict_refusal_drops_the_citations_the_model_still_quoted():
    def handler(request: httpx.Request) -> httpx.Response:
        return verdict_reply({"refusal": True, "answer": "во фрагментах нет данных о ставке [c1]"})

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    await plugin.setup(
        RewriteSettings(base_url="http://test", model="m", json_verdict=True), PluginDeps()
    )
    try:
        answer = await plugin.answer("ставка", [hit("c1", "текст")], AnswerOptions())
        assert answer.refused is True
        assert answer.citations == (), "a refusal must not cite the chunk it read"
        assert answer.text == "во фрагментах нет данных о ставке"
    finally:
        await plugin.aclose()


async def test_json_verdict_refusal_without_prose_falls_back_to_the_refusal_line():
    def handler(request: httpx.Request) -> httpx.Response:
        return verdict_reply({"refusal": True, "answer": "  "})

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    await plugin.setup(
        RewriteSettings(base_url="http://test", model="m", json_verdict=True), PluginDeps()
    )
    try:
        answer = await plugin.answer("ставка", [hit("c1", "текст")], AnswerOptions())
        assert answer.refused is True
        assert answer.text == REFUSAL_FALLBACK
    finally:
        await plugin.aclose()


async def test_json_verdict_answer_keeps_the_markers_it_cites():
    def handler(request: httpx.Request) -> httpx.Response:
        return verdict_reply({"refusal": False, "answer": "Ставка 6 процентов [c1]"})

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    await plugin.setup(
        RewriteSettings(base_url="http://test", model="m", json_verdict=True), PluginDeps()
    )
    try:
        answer = await plugin.answer("ставка", [hit("c1", "ставка 6 процентов")], AnswerOptions())
        assert answer.refused is False
        assert answer.text == "Ставка 6 процентов [c1]"
        assert [c.chunk_id for c in answer.citations] == ["c1"]
    finally:
        await plugin.aclose()


async def test_a_cut_answer_is_marked_and_not_asked_again():
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Ставка 6"}, "finish_reason": "length"}]},
        )

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    await plugin.setup(RewriteSettings(base_url="http://test", model="m"), PluginDeps())
    try:
        answer = await plugin.answer("ставка", [hit("c1", "ставка 6")], AnswerOptions())
        assert len(bodies) == 1, "a cut answer is not re-asked for its tail"
        assert answer.text == "Ставка 6" + TRUNCATED_MARKER
        assert not hasattr(answer, "truncated")
    finally:
        await plugin.aclose()


async def test_attrs_carry_no_citation_verification_tally():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Ставка 6 [c1]"}, "finish_reason": "stop"}]},
        )

    plugin = RewriteAnswerer(transport=httpx.MockTransport(handler))
    await plugin.setup(RewriteSettings(base_url="http://test", model="m"), PluginDeps())
    try:
        answer = await plugin.answer("ставка", [hit("c1", "ставка 6")], AnswerOptions())
        assert "verification" not in answer.attrs
    finally:
        await plugin.aclose()
