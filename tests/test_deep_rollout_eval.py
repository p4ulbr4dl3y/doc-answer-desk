"""The eval tool is a measuring instrument, and this project has been lied to by its own report.

The plain adapter was reported as "95% refusals" on one test and 86% on another, and "16 rows of
invented numbers" that were read from the window. So the pieces that decide a number - which row
represents a question, how a group is stratified, how a rate is formed - are pinned here, not
inspected by eye after a paid run.
"""

from __future__ import annotations

import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

import pytest  # noqa: E402
from deep_rollout_eval import (  # noqa: E402
    answerable_of,
    completed_ids,
    first_rows,
    guard_rows,
    guard_selection,
    guard_thinking,
    parse_call,
    queries_of,
    question_of,
    rows_all,
    summarise,
)


def row(query: str, *, turn: str, reference: str = "38,7", extra: int = 0) -> dict:
    prompt = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "Вопрос: " + query + ("x" * extra)},
    ]
    return {
        "prompt": prompt,
        # A real row carries the tool schema, and so must this one: with `tools=None` the stub
        # policy answers on the first step and the forced-final path is never reached.
        "tools": [{"type": "function", "function": {"name": "search_documents"}}],
        "meta": {"query": query, "reference": reference, "turn": turn, "fact_elsewhere": True},
    }


def write(tmp_path: pathlib.Path, rows: list[dict]) -> pathlib.Path:
    path = tmp_path / "rows.jsonl"
    path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in rows))
    return path


def test_one_row_per_question_and_the_shortest_wins(tmp_path: pathlib.Path) -> None:
    """A question sampled at three turns must not weigh three times, and turn 0 is the shortest."""
    path = write(
        tmp_path,
        [
            row("q1", turn="tool_call", extra=500),
            row("q1", turn="final", extra=0),
            row("q2", turn="final", extra=10),
            # No reference means it cannot be scored; it must not enter the sample at all.
            {"prompt": [{"role": "user", "content": "Вопрос: q3"}], "meta": {"query": "q3"}},
        ],
    )
    rows = first_rows(path)
    assert [item["meta"]["query"] for item in rows] == ["q1", "q2"]
    assert rows[0]["meta"]["turn"] == "final"


def test_parse_call_reads_the_xml_and_nothing_else() -> None:
    body = (
        "<tool_call><function=search_documents>"
        "<parameter=queries>ставка\nналог</parameter>"
        "</function></tool_call>"
    )
    assert queries_of(parse_call(body) or {}) == ["ставка", "налог"]
    assert parse_call("Ответ: 38,7 процента [0123456789abcdef].") is None


def test_summary_stratifies_by_what_the_corpus_allows() -> None:
    """Refusal is right on an empty corpus and wrong on a full one, so one rate cannot hold both."""
    base = {
        "citations_valid": True,
        "figures_outside": [],
        "number_recall": 1.0,
        "reward": 2.0,
        "tool_calls": 2,
        "duplicates": 0,
        "malformed": 0,
        "seconds": 5.0,
        "terms": {},
    }
    rows = [
        {**base, "fact_elsewhere": True, "found": True, "refused": False},
        {**base, "fact_elsewhere": True, "found": False, "refused": True},
        {
            **base,
            "fact_elsewhere": False,
            "unanswerable": True,
            "found": False,
            "refused": True,
            "reward": 1.0,
        },
        {
            **base,
            "fact_elsewhere": False,
            "unanswerable": True,
            "found": False,
            "refused": False,
            "reward": -1.0,
        },
    ]
    report = summarise(rows)
    assert report["found_rate"] == 0.5
    assert report["over_decline"] == 0.5
    assert report["refusal_right"] == 0.5
    assert report["questions"] == 4
    assert report["errors"] == 0
    assert report["mean_tool_calls"] == 2.0


def test_errors_are_counted_not_silently_dropped() -> None:
    """A dead server must lower the score and raise a flag, not disappear from the mean."""
    report = summarise(
        [
            {
                "query": "q",
                "error": "ReadTimeout: 600s",
                "turns": [],
            }
        ]
    )
    assert report["questions"] == 1
    assert report["errors"] == 1
    assert report["found_rate"] == 0.0


def test_a_run_that_never_stops_searching_is_asked_for_an_answer(
    tmp_path: pathlib.Path, monkeypatch
) -> None:
    """Production never ends a turn on a tool call, so the stand must not either.

    The plugin appends `FORCED_FINAL_PROMPT` and asks once more with no tools. Without that step
    a quarter of the stand's rows were reported as "no answer", which is not an outcome the
    deployed stack can produce - and the rows whose fact was in the window were counted as if the
    model had never been given the chance to answer.
    """
    import deep_rollout_eval as module

    calls: list[dict] = []

    class StubbornPolicy:
        def reply(self, messages, tools, kwargs):
            calls.append({"tools": tools, "messages": list(messages)})
            if tools is None:
                return {"role": "assistant", "content": "ОТКАЗ: фактов нет.", "truncated": False}
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"call-{len(calls)}",
                        "type": "function",
                        "function": {"name": "search_documents", "arguments": {"queries": ["a"]}},
                    }
                ],
            }

    class QuietEnv:
        def call(self, queries: list[str], **_: object):
            import deep_env_client

            return deep_env_client.Observation(
                text="Новых фрагментов: 1.\n[0123456789abcdef] document=d pages=1",
                hits=({"id": "0123456789abcdef", "score": 1.0},),
                fresh=1,
                repeats=0,
                seconds=0.1,
                cached=False,
            )

    result = module.run_one(
        StubbornPolicy(), QuietEnv(), row("q1", turn="first-search"), max_steps=2, max_tool_calls=2
    )
    assert result["budget"] is True
    assert result["refused"] is True
    # The last call is the forced one: no tools, and the plugin's own sentence at the end.
    assert calls[-1]["tools"] is None
    assert calls[-1]["messages"][-1]["content"] == module.FORCED_FINAL_PROMPT


def searcher_row(query: str, *, source: str = "", answerable: bool = True) -> dict:
    return {
        "prompt": [{"role": "system", "content": "s"}, {"role": "user", "content": query}],
        "tools": [
            {"type": "function", "function": {"name": "search_documents"}},
            {"type": "function", "function": {"name": "finish_search"}},
        ],
        "meta": {
            "query": query,
            "reference": "38,7",
            "source_chunk_id": source,
            "fact_elsewhere": answerable,
            "variant": "search",
        },
    }


class ScriptedPolicy:
    """Replays a written script of calls, and remembers whether tools were ever withheld."""

    def __init__(self, script: list[dict | str]) -> None:
        self.script = list(script)
        self.tool_less: list[dict] = []

    def reply(self, messages, tools, kwargs):
        if tools is None:
            self.tool_less.append({"messages": list(messages)})
        step = self.script.pop(0) if self.script else "ОТКАЗ: фактов нет."
        if isinstance(step, str):
            return {"role": "assistant", "content": step, "truncated": False}
        return {"role": "assistant", "content": None, "tool_calls": [step]}


def call(name: str, arguments: dict, index: int = 0) -> dict:
    return {
        "id": f"call-{index}",
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


class OneHitEnv:
    """One chunk comes back, and it is the chunk the question was cut from."""

    def __init__(self) -> None:
        self.queries: list[list[str]] = []

    def call(self, queries: list[str], **_: object):
        import deep_env_client

        self.queries.append(list(queries))
        return deep_env_client.Observation(
            text="Новых фрагментов: 1.\n[0123456789abcdef] document=d pages=1",
            hits=({"id": "0123456789abcdef", "score": 1.0},),
            fresh=1,
            repeats=0,
            seconds=0.1,
            cached=False,
        )


def test_a_searcher_stops_on_finish_search_without_a_second_chat_call() -> None:
    """The whole point of the tool: saying `found` ends the turn, and prod never asks again."""
    import deep_rollout_eval as module

    policy = ScriptedPolicy(
        [
            call("search_documents", {"queries": ["ставка"]}, 0),
            call("finish_search", {"found": True}, 1),
        ]
    )
    result = module.run_one(
        policy,
        OneHitEnv(),
        searcher_row("q1", source="0123456789abcdef"),
        max_steps=4,
        max_tool_calls=6,
        mode="search",
    )
    assert result["handoff"] == "found"
    assert result["coverage"] is True
    assert result["tool_calls"] == 1
    # No forced final: the searcher hands the window over, the answer is plain's job.
    assert policy.tool_less == []
    assert result["reward"] is None


def test_a_searcher_that_says_not_found_hands_over_the_window_it_has() -> None:
    import deep_rollout_eval as module

    policy = ScriptedPolicy(
        [
            call("search_documents", {"queries": ["ставка"]}, 0),
            call("finish_search", {"found": False}, 1),
        ]
    )
    result = module.run_one(
        policy,
        OneHitEnv(),
        searcher_row("q1", answerable=False),
        max_steps=4,
        max_tool_calls=6,
        mode="search",
    )
    assert result["handoff"] == "not-found"
    # Nothing to cover, and refusing is scored by the plain answerer on the passed window.
    assert result["coverage"] is False
    assert policy.tool_less == []


def test_a_finish_the_server_could_not_read_does_not_end_the_turn() -> None:
    """`parse_finish` refuses junk, so the stand must too - otherwise a stop is invented."""
    import deep_rollout_eval as module

    policy = ScriptedPolicy(
        [
            call("finish_search", {}, 0),
            call("finish_search", {"found": "почти"}, 1),
            call("finish_search", {"found": True}, 2),
        ]
    )
    result = module.run_one(
        policy,
        OneHitEnv(),
        searcher_row("q1", source="0123456789abcdef"),
        max_steps=4,
        max_tool_calls=6,
        mode="search",
    )
    assert result["malformed"] == 2
    assert result["handoff"] == "found"
    assert result["tool_calls"] == 0


def test_a_searcher_that_writes_prose_is_labelled_text_not_found() -> None:
    import deep_rollout_eval as module

    policy = ScriptedPolicy(["Ответ: 38,7 процента."])
    result = module.run_one(
        policy,
        OneHitEnv(),
        searcher_row("q1", source="0123456789abcdef"),
        max_steps=4,
        max_tool_calls=6,
        mode="search",
    )
    assert result["handoff"] == "text"
    assert result["coverage"] is False


def test_a_searcher_that_burns_the_budget_says_so() -> None:
    import deep_rollout_eval as module

    policy = ScriptedPolicy(
        [call("search_documents", {"queries": ["a"]}, index) for index in range(3)]
    )
    result = module.run_one(
        policy,
        OneHitEnv(),
        searcher_row("q1", source="0123456789abcdef"),
        max_steps=4,
        max_tool_calls=2,
        mode="search",
    )
    assert result["handoff"] == "budget"
    assert result["tool_calls"] == 2


def test_the_search_report_is_coverage_and_nothing_else() -> None:
    """A searcher is not asked for an answer, so an answer rate in its report is a lie."""
    base = {
        "tool_calls": 2,
        "duplicates": 0,
        "malformed": 0,
        "seconds": 5.0,
        "truncated": False,
        "variant": "search",
        "coverage": True,
        "coverage_text": True,
        "handoff": "found",
        "found": False,
        "refused": False,
        "reward": None,
    }
    rows = [
        {**base, "fact_elsewhere": True},
        {**base, "fact_elsewhere": True, "coverage": False, "coverage_text": True},
        {
            **base,
            "fact_elsewhere": True,
            "coverage": False,
            "coverage_text": False,
            "handoff": "steps",
        },
        {
            **base,
            "fact_elsewhere": False,
            "unanswerable": True,
            "coverage": False,
            "handoff": "not-found",
        },
        {
            **base,
            "fact_elsewhere": False,
            "unanswerable": True,
            "coverage": False,
            "handoff": "found",
        },
    ]
    report = summarise(rows, mode="search")
    assert report["coverage"] == 0.333
    assert report["coverage_text"] == 0.667
    assert report["give_up_right"] == 0.5
    assert report["false_stop"] == 0.5
    assert report["handoffs"]["found"] == 3
    assert "found_rate" not in report
    assert "mean_reward" not in report


def test_found_flag_reads_a_bool_a_word_and_refuses_the_rest() -> None:
    import deep_rollout_eval as module

    assert module.found_flag({"found": True}) is True
    assert module.found_flag({"found": "false"}) is False
    assert module.found_flag({"found": "true"}) is True
    assert module.found_flag({}) is None
    assert module.found_flag({"found": "может быть"}) is None


def test_a_control_row_is_not_a_refusal_verdict() -> None:
    """`fact_elsewhere=False` used to mean "must say no".

    It does not: the question was cut from a chunk, so its reference is in the index whatever the
    flag says (measured: 22 of 22). Scoring refusal on those rows rewards saying no to a fact that
    sits one search away.
    """
    control = {
        "fact_elsewhere": False,
        "unanswerable": False,
        "handoff": "found",
        "refused": False,
        "tool_calls": 1,
        "duplicates": 0,
        "malformed": 0,
        "seconds": 1.0,
        "coverage": True,
        "coverage_text": True,
    }
    rows = [control, {**control, "coverage": False}]
    report = summarise(rows, mode="search")
    assert report["empty_rows"] == 0
    # `None`, not 0.0: a metric with no rows is not a measurement.
    assert report["give_up_right"] is None
    assert report["false_stop"] is None


def test_only_a_corpus_without_the_document_is_asked_to_give_up() -> None:
    control = {
        "fact_elsewhere": False,
        "unanswerable": True,
        "handoff": "not-found",
        "refused": True,
        "tool_calls": 1,
        "duplicates": 0,
        "malformed": 0,
        "seconds": 1.0,
        "coverage": False,
        "coverage_text": False,
    }
    rows = [control, {**control, "handoff": "found", "refused": False}]
    report = summarise(rows, mode="search")
    assert report["empty_rows"] == 2
    assert report["give_up_right"] == 0.5
    assert report["false_stop"] == 0.5


def test_an_errored_row_is_asked_again(tmp_path: pathlib.Path) -> None:
    """A transport error is not a measurement; resuming past it hides the outage.

    This is not hypothetical: on 7 November the embedder on :8098 was down, 28 of 44 rows failed,
    and the resume set contained all of them - a second run would have reported sixteen rows.
    """
    out = tmp_path / "out.jsonl"
    out.write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False)
            for row in (
                {"id": "a", "query": "вопрос а", "handoff": "found"},
                {"id": "b", "query": "вопрос б", "error": "HTTPError: HTTP Error 500"},
                {"query": "вопрос в", "handoff": "found"},
            )
        )
        + "\n"
    )
    assert completed_ids(out) == {"a", "вопрос в"}


def test_a_missing_out_file_has_nothing_done(tmp_path: pathlib.Path) -> None:
    assert completed_ids(tmp_path / "nothing.jsonl") == set()


def test_a_first_run_writes_and_reads_an_empty_sink(tmp_path):
    """An empty sink is the normal first run: reading it before the check killed a finished run."""
    out = tmp_path / "never-written.jsonl"
    assert not out.is_file()
    lines = out.read_text().splitlines() if out.is_file() else []
    assert lines == []


def plain_row(question: str, reference: str = "28.02.2025") -> dict:
    return {
        "prompt": [
            {"role": "system", "content": "…"},
            {"role": "user", "content": f"Вопрос: {question}\n\nУже найденные фрагменты:\n…"},
        ],
        "completion": [],
        "meta": {"id": "doc:positive", "variant": "positive", "reference": reference},
    }


def test_a_row_without_meta_query_is_found_by_its_question_line(tmp_path):
    """The plain export never carried `meta.query`: 154 rows dropped as if the set was empty."""
    path = tmp_path / "plain.jsonl"
    path.write_text(json.dumps(plain_row("Какой срок сдачи отчёта?"), ensure_ascii=False) + "\n")
    assert question_of(plain_row("Какой срок сдачи отчёта?")) == "Какой срок сдачи отчёта?"
    assert len(rows_all(path)) == 1
    assert len(first_rows(path)) == 1


def test_a_question_of_three_dots_is_not_a_question():
    assert question_of(plain_row("...")) == ""


def test_the_example_question_in_the_teaching_prompt_is_not_the_question(tmp_path):
    """The v9 prompt teaches by example, and its examples are questions.

    `Вопрос: какой штраф за просрочку аренды? -> ...` sits in the system message, so reading every
    message in order returned that tutorial line for all 346 rows of the SFT export. `first_rows`
    then kept one question out of 346 and the stand measured a single row while printing a full
    report - the quiet version of the zero-row bug this loader was already fixed for.
    """

    def tutorial_row(question: str) -> dict:
        return {
            "prompt": [
                {
                    "role": "system",
                    "content": "Правила.\nВопрос: какой штраф за просрочку аренды? -> Ответ: ...\n",
                },
                {"role": "user", "content": f"Вопрос: {question}\n\nУже найденные фрагменты:\n…"},
            ],
            "meta": {"id": "doc:positive", "variant": "positive", "reference": "28.02.2025"},
        }

    assert question_of(tutorial_row("Какая ставка в августе?")) == "Какая ставка в августе?"
    path = tmp_path / "tutorial.jsonl"
    rows = [tutorial_row(f"Вопрос: вопрос номер {index}?") for index in range(3)]
    path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in rows))
    assert len(first_rows(path)) == 3


def test_one_question_out_of_many_rows_stops_the_run(tmp_path):
    """A ratio is reported; only the unambiguous case - one question out of a file - is fatal."""
    path = tmp_path / "collapsed.jsonl"
    path.write_text("")
    with pytest.raises(SystemExit):
        guard_selection(path, 346, 1)
    guard_selection(path, 362, 351)  # the plain validation set's real ratio: nothing to report


def test_the_question_reaches_the_metrics_without_meta_query():
    """`number_recall` subtracts the figures the question stated; an empty question inflates it.

    The plain export keeps its question in the user message, and `run_one` read `meta.query`, so
    every plain row was scored against the empty string: a number the question itself supplied
    counted as the answer's own recall, and the same number counted as a fabrication. Both counters
    are documented as ones that must not be wrong, so they are pinned here.
    """
    import deep_rollout_eval as module

    class OneAnswer:
        def reply(self, messages, tools, kwargs):
            return {
                "role": "assistant",
                "content": "Ставка 38,7% [0123456789abcdef]",
                "truncated": False,
            }

    class NoEnv:
        def call(self, queries, **_: object):
            raise AssertionError("an answering row must not search")

    answer = plain_row(
        "Какая ставка была в августе 2023 года?", reference="в 2023 году ставка 38,7"
    )
    result = module.run_one(OneAnswer(), NoEnv(), answer, max_steps=1, max_tool_calls=1)
    # The gold holds 2023 and 38,7; the question said 2023, so only 38,7 is the answer's job.
    assert result["number_recall"] == 1.0
    assert result["query"] == "Какая ставка была в августе 2023 года?"


def test_an_empty_selection_is_not_a_clean_run():
    with pytest.raises(SystemExit):
        guard_rows([])


def test_a_row_without_enable_thinking_is_not_the_same_experiment():
    """The first plain-v9 stand ran with the template's thinking default and read empty answers.

    Nine of thirty-five rows came back `finish_reason=length` with no text; the prompt was fine
    and the model was answering the wrong question. The guard refuses the file instead.
    """
    with_thinking_off = plain_row("Сколько денег в резерве?")
    with_thinking_off["chat_template_kwargs"] = {"enable_thinking": False}
    guard_thinking([with_thinking_off], allow=False)  # the good shape passes
    guard_thinking([plain_row("Сколько денег в резерве?")], allow=True)  # the escape hatch
    thinking_on = plain_row("Сколько денег в резерве?")
    thinking_on["chat_template_kwargs"] = {"enable_thinking": True}
    for row in (plain_row("Сколько денег в резерве?"), thinking_on):
        with pytest.raises(SystemExit):
            guard_thinking([row], allow=False)


def test_over_decline_falls_back_to_the_plain_sets_own_variant():
    """A plain set carries no `fact_elsewhere`; reading 0.0 there hid 264 refusals out of 280."""
    base = {
        "citations_valid": True,
        "figures_outside": [],
        "number_recall": 1.0,
        "reward": 1.0,
        "tool_calls": 1,
        "duplicates": 0,
        "malformed": 0,
        "seconds": 3.0,
        "terms": {},
        "fact_elsewhere": False,
        "found": False,
    }
    rows = [
        {**base, "variant": "positive", "refused": True},
        {**base, "variant": "positive", "refused": False},
        {**base, "variant": "refusal", "refused": True},
        {**base, "variant": "refusal", "refused": False},
    ]
    report = summarise(rows)
    assert report["over_decline"] == 0.5
    assert report["refusal_right"] == 0.5
    assert report["variants"] == {"positive": 2, "refusal": 2}
    # Nothing says which rows carry the fact, so the rate is unmeasured, not zero.
    assert summarise([{**base, "refused": True}])["over_decline"] is None


def scored(**over: object) -> dict:
    """A row as the stand writes it, with everything but the flags under test held still."""
    base = {
        "citations_valid": True,
        "figures_outside": [],
        "number_recall": 1.0,
        "reward": 1.0,
        "tool_calls": 1,
        "duplicates": 0,
        "malformed": 0,
        "seconds": 3.0,
        "terms": {},
        "found": False,
        "refused": False,
        "variant": "positive",
        "fact_elsewhere": False,
        "fact_in_prompt": False,
        "unanswerable": False,
        "answerable": True,
    }
    return {**base, **over}


def test_a_stop_row_is_answerable_though_the_fact_is_not_elsewhere():
    """`fact_elsewhere=False` is not a refusal licence: a stop row was handed its own answer.

    All 22 control rows of the v2 hybrid fold are this shape - `fact_in_prompt=True`, the searcher
    stopped because the fact was in hand, five fragments in the window. Reading answerability off
    `fact_elsewhere` put them in `refusal_right`, so the model's twelve grounded answers on them
    were reported as false answers and the ten refusals as correct ones.
    """
    rows = [
        scored(fact_in_prompt=True, refused=False),
        scored(fact_in_prompt=True, refused=True),
    ]
    report = summarise(rows)
    assert report["over_decline"] == 0.5
    # No row here says "there is no answer", so no refusal can be checked against that claim.
    assert report["refusal_right"] is None


def test_a_give_up_row_is_the_one_whose_refusal_is_right():
    """A corpus-empty row refuses correctly; a stop row does not.

    The two used to share a bucket, and that bucket is what `refusal_right` was read from.
    """
    rows = [
        scored(variant="refusal", answerable=False, unanswerable=True, refused=True),
        scored(variant="refusal", answerable=False, unanswerable=True, refused=False),
        scored(variant="positive", fact_in_prompt=True, refused=False),
    ]
    report = summarise(rows)
    assert report["refusal_right"] == 0.5
    assert report["over_decline"] == 0.0
    assert report["empty_rows"] == 2


def test_the_sets_own_label_outranks_a_stale_flag():
    """A fold labels a row by what its window holds; the flag beside it says something else.

    The label is what the model was judged by, so it wins: a `stop` row whose fact the five-fragment
    cap dropped is a refusal row, whatever `fact_in_prompt` said about the window before the cap.
    """
    assert not answerable_of({"variant": "refusal", "fact_in_prompt": True})
    assert answerable_of({"variant": "positive", "fact_elsewhere": False})


def test_a_row_the_world_was_built_without_is_refused_even_if_a_flag_flaps():
    """`unanswerable` outranks the others: a contradictory row must not pay for a refusal."""
    report = summarise(
        [scored(unanswerable=True, fact_elsewhere=True, answerable=False, refused=True)]
    )
    assert report["over_decline"] is None
    assert report["refusal_right"] == 1.0


def test_answerability_is_read_from_the_flags_the_set_carries():
    """One rule for three shapes of row: search, stop, plain - `unanswerable` above all."""
    assert answerable_of({"variant": "search", "fact_elsewhere": True})
    assert answerable_of({"variant": "stop", "fact_in_prompt": True})
    assert answerable_of({"variant": "stop", "fact_in_window": True})
    # A plain answerer set has no flags at all: its `variant` is the only thing that can speak.
    assert answerable_of({"variant": "positive"})
    assert not answerable_of({"variant": "give-up"})
    assert not answerable_of({"variant": "give-up", "unanswerable": True})
    assert not answerable_of({"variant": "stop", "fact_in_prompt": True, "unanswerable": True})
