"""The searcher cut has to stop at the right state, and each way of getting it wrong is silent.

Three of these were live bugs in the first run of the builder: coverage counted the system prompt's
list of prior ids as visible text (so a refusal became a stop), a bracketed id never compared equal
to a bare `source_chunk_id` (so coverage by the sharp test read zero out of 763 tool results), and a
trace that never covered the fact produced no terminal row at all (so the set had no give-up
example). Each of them produces a well-formed dataset that teaches the wrong action.

    uv run pytest tests/test_deep_search_rows.py
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "labs"))

import deep_search_rows as dsr

QUESTION = {
    "query": "Какая выручка за год?",
    "reference": "выручка выросла на 12 процентов до 300 миллионов рублей",
    "document_id": "doc-1",
    "source_chunk_id": "aaaaaaaaaaaaaaaa",
    "split": "train",
    "category": "plain",
}
OTHER = "bbbbbbbbbbbbbbbb"
FRAGMENT = "Выручка выросла на 12 процентов до 300 миллионов рублей по итогам года."
NOISE = "Совет директоров утвердил новый состав комитета по аудиту."


def search_turn(queries: list[str], turn: int = 0) -> dict:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": f"call-{turn}",
                "type": "function",
                "function": {"name": "search_documents", "arguments": {"queries": queries}},
            }
        ],
    }


def tool_result(text: str, chunk_id: str) -> dict:
    return {"role": "tool", "content": f"[{chunk_id}] document=doc-1 pages=1-2\n{text}"}


def trace(
    *, searches: int, cover_at: int | None, final: str = "Ответ про выручку.", prior: bool = True
):
    """A trace with `searches` search turns; tool result number `cover_at` carries the fact."""
    system = "Ты - ассистент по поиску в документах."
    if prior:
        system += (
            "\n\nРежим глубокого поиска: первый проход уже ответил отказом.\n"
            f"Уже показанные chunk_id (2): {OTHER}, cccccccccccccccc"
        )
    messages = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": "Вопрос: Какая выручка за год?\n\nУже найденные фрагменты:\n(пусто)",
        },
    ]
    for turn in range(searches):
        messages.append(search_turn([f"запрос {turn}"], turn))
        hit = turn == cover_at
        messages.append(
            tool_result(
                FRAGMENT if hit else NOISE,
                QUESTION["source_chunk_id"] if hit else OTHER,
            )
        )
    return {
        "query": QUESTION["query"],
        "messages": messages,
        "final": {"content": final},
        "searches": [{} for _ in range(searches)],
        "meta": {"index_hash": "x", "template_sha256": "y", "namespace": "ns", "spec_sha256": "s"},
    }


def build(record, question=QUESTION):
    return dsr.build_rows(record, question, tools=[], kwargs={"enable_thinking": False})


def test_the_prior_id_list_in_the_system_prompt_is_not_visible_text():
    # The recovery block names fragments the first pass checked; their text is not in the prompt.
    record = trace(searches=1, cover_at=None)
    state = dsr.states(record, QUESTION)[0]
    assert dsr.tool_ids(state["prompt"]) == set()
    assert state["found"] is False


def test_coverage_by_source_chunk_survives_the_brackets():
    record = trace(searches=1, cover_at=0)
    state = dsr.states(record, QUESTION)[-1]
    assert state["found"] is True
    assert state["by_source"] is True


def test_a_trace_that_covers_stops_at_the_first_covering_state():
    record = trace(searches=2, cover_at=1)
    rows, dropped = build(record)
    assert [row["meta"]["variant"] for row in rows] == ["search", "search", "stop"]
    assert dropped["over_search_states"] == 0
    stop = rows[-1]["completion"][0]["tool_calls"][0]["function"]
    assert stop["name"] == "finish_search"
    assert stop["arguments"] == {"found": True}


def test_more_searches_than_needed_are_dropped_not_taught():
    # A trace that keeps searching after the window already had the fact must not teach that.
    record = trace(searches=2, cover_at=0)
    record["messages"].append(search_turn(["третий запрос"], 9))
    record["messages"].append(tool_result(NOISE, OTHER))
    rows, dropped = build(record)
    assert [row["meta"]["variant"] for row in rows] == ["search", "stop"]
    assert dropped["over_search_states"] == 2


def test_a_trace_that_never_covers_ends_with_a_give_up_row():
    rows, _ = build(trace(searches=2, cover_at=None))
    assert [row["meta"]["variant"] for row in rows] == ["search", "search", "give-up"]
    finish = rows[-1]["completion"][0]["tool_calls"][0]["function"]
    assert finish["arguments"] == {"found": False}


def test_the_plugin_forced_final_message_is_not_part_of_the_decision():
    record = trace(searches=1, cover_at=0)
    record["messages"].append(
        {"role": "user", "content": dsr.FORCED_FINAL_PROMPT + " Ответь по найденному."}
    )
    rows, _ = build(record)
    assert all(
        dsr.FORCED_FINAL_PROMPT not in str(message.get("content") or "")
        for row in rows
        for message in row["prompt"]
    )


def test_the_recovery_block_is_rebuilt_in_searcher_words():
    with_prior = dsr.system_prompt(trace(searches=1, cover_at=0))
    assert "finish_search" in with_prior
    assert "Уже показанные chunk_id (2)" in with_prior
    assert "Ответь" not in with_prior
    bare = dsr.system_prompt(trace(searches=1, cover_at=0, prior=False))
    assert "Режим глубокого поиска" not in bare


def test_a_stop_without_sharp_evidence_is_refused():
    rows, _ = build(trace(searches=1, cover_at=0))
    stop = rows[-1]
    stop["meta"]["found_by_source_chunk"] = False
    stop["meta"]["found_verbatim"] = False
    assert dsr.audit(stop) == "stop_without_evidence"


def test_a_search_where_the_fact_was_visible_is_refused():
    rows, _ = build(trace(searches=2, cover_at=0))
    search = rows[0]
    search["meta"]["fact_in_prompt"] = True
    assert dsr.audit(search) == "search_with_fact"


def test_the_finish_flag_must_agree_with_the_variant():
    rows, _ = build(trace(searches=1, cover_at=None))
    give_up = rows[-1]
    give_up["completion"][0]["tool_calls"][0]["function"]["arguments"] = {"found": True}
    assert dsr.audit(give_up) == "finish-disagrees-with-variant"


def test_a_search_must_carry_one_to_three_queries():
    rows, _ = build(trace(searches=2, cover_at=0))
    search = rows[0]
    for bad in ([], ["a", "b", "c", "d"], ["  "]):
        search["completion"][0]["tool_calls"][0]["function"]["arguments"] = {"queries": bad}
        assert dsr.audit(search) == "queries-shape" or dsr.audit(search) == "queries-empty"


def test_the_rows_carry_the_plugin_prompt_and_tools():
    """The dataset must not be able to drift from what the plugin sends.

    Both are imported from `ocrrag_plugin_answerer_agent`, so a reworded prompt or a changed
    schema fails here instead of silently costing an hour of GPU on rows the model never sees
    in that shape.
    """
    from ocrrag_plugin_answerer_agent.settings import AgentSettings
    from ocrrag_plugin_answerer_agent.tools import (
        FINISH_TOOL_NAME,
        SEARCH_TOOL_NAME,
        finish_tool,
        search_tool,
    )

    settings = AgentSettings(mode="search")
    tools = [search_tool(max_k=6), finish_tool()]
    record = trace(searches=1, cover_at=0)
    rows, _ = dsr.build_rows(record, QUESTION, tools, {"enable_thinking": False})
    row = rows[-1]
    prompt = row["prompt"][0]["content"]
    assert prompt.startswith(settings.search_prompt)
    assert settings.search_recovery_prompt.strip() in prompt
    names = [tool["function"]["name"] for tool in row["tools"]]
    assert names == [SEARCH_TOOL_NAME, FINISH_TOOL_NAME]
    assert row["tools"][1]["function"]["parameters"]["required"] == ["found"]


def test_a_duplicate_query_resolves_by_the_initial_window_and_searches():
    """The plain set has a paired and an elsewhere row for one question text.

    Collector traces carry no id, so keying only by text gives every fact-elsewhere trace the
    paired row's bucket. The source in the first user turn, or a search when it is absent, is
    the discriminator that survives the missing id.
    """
    paired = {**QUESTION, "id": "q:window", "bucket": "fact-in-window", "fact_in_window": True}
    elsewhere = {
        **QUESTION,
        "id": "q:refusal",
        "bucket": "fact-elsewhere",
        "fact_in_window": False,
        "fact_elsewhere": True,
    }
    candidates = {dsr.norm(QUESTION["query"]): [paired, elsewhere]}
    in_window = {
        "query": QUESTION["query"],
        "messages": [
            {
                "role": "user",
                "content": f"Вопрос: {QUESTION['query']}\n[{QUESTION['source_chunk_id']}] фрагмент",
            }
        ],
        "searches": [],
    }
    searched = {
        "query": QUESTION["query"],
        "messages": [{"role": "user", "content": f"Вопрос: {QUESTION['query']}\n(пусто)"}],
        "searches": [{"queries": ["x"]}],
    }
    assert dsr.resolve_question(in_window, {}, candidates)["bucket"] == "fact-in-window"
    assert dsr.resolve_question(searched, {}, candidates)["bucket"] == "fact-elsewhere"


def test_an_unanswerable_trace_ends_in_give_up_even_if_the_teacher_said_found():
    question = {**QUESTION, "unanswerable": True, "bucket": "corpus-empty"}
    rows, _ = build(trace(searches=1, cover_at=0), question)
    assert [row["meta"]["variant"] for row in rows] == ["search", "give-up"]
    assert rows[-1]["completion"][0]["tool_calls"][0]["function"]["arguments"] == {"found": False}
