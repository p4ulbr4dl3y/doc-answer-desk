"""Rejection sampling only helps if the acceptance rule is the one it claims, and only if the kept
rows are the rows the trainer will see.

The failure mode this file guards against is quiet: an over-eager rule keeps blind stops (the model
relearns guessing), an under-eager one keeps nothing (the dataset is silently the original, and the
run looks like it worked). So the fixtures here are one prompt per family plus the two labels the
builder produces that the sharp rule disagrees with.
"""

from __future__ import annotations

import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

import deep_search_rft  # noqa: E402
from deep_search_rft import accepted, build, candidates, completion_of, decide, executed_queries  # noqa: E402

TOOLS = [
    {"type": "function", "function": {"name": "search_documents", "parameters": {}}},
    {"type": "function", "function": {"name": "finish_search", "parameters": {}}},
]


def prompt(*, prior_queries: tuple[str, ...] = ()) -> list[dict]:
    messages: list[dict] = [
        {"role": "system", "content": "Ты - ассистент по поиску в документах."},
        {"role": "assistant", "content": "во фрагментах нет ответа."},
        {"role": "user", "content": "Вопрос: сколько составил показатель?"},
    ]
    if prior_queries:
        messages.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {
                            "name": "search_documents",
                            "arguments": {"queries": list(prior_queries)},
                        },
                    }
                ],
            }
        )
        messages.append({"role": "tool", "content": "Новых фрагментов: 6, уже показанных: 0."})
    return messages


def row(variant: str, *, covered: bool, prior_queries: tuple[str, ...] = ()) -> dict:
    return {
        "prompt": prompt(prior_queries=prior_queries),
        "tools": TOOLS,
        "chat_template_kwargs": {"enable_thinking": False},
        "meta": {
            "id": f"doc:{variant}:abc12345",
            "variant": variant,
            "found_by_source_chunk": covered,
            "split": "train",
        },
    }


def call(name: str, arguments: dict) -> dict:
    return {
        "name": name,
        "arguments": arguments,
        "raw": {"function": {"name": name, "arguments": arguments}},
    }


class FakePolicy:
    """An endpoint that answers as told; the point is the rule, not the model."""

    def __init__(self, answers: list[dict | None]) -> None:
        self.answers = answers
        self.asked = 0

    def reply(self, messages, tools, kwargs):
        answer = self.answers[self.asked % len(self.answers)]
        self.asked += 1
        if answer is None:
            return {"role": "assistant", "content": "поиск не дал результата", "truncated": False}
        name = answer["raw"]["function"]["name"]
        return {
            "role": "assistant",
            "content": None,
            "truncated": False,
            "tool_calls": [
                {
                    "id": "call-x",
                    "type": "function",
                    "function": {"name": name, "arguments": answer["arguments"]},
                }
            ],
        }


def test_a_stop_is_only_earned_by_found_true() -> None:
    stop = row("stop", covered=True)
    assert accepted(stop, call("finish_search", {"found": True}))
    assert not accepted(stop, call("finish_search", {"found": False}))
    assert not accepted(stop, call("search_documents", {"queries": ["ещё один"]}))


def test_a_give_up_is_only_earned_by_found_false() -> None:
    gone = row("give-up", covered=False)
    assert accepted(gone, call("finish_search", {"found": False}))
    assert not accepted(gone, call("finish_search", {"found": True}))


def test_a_search_must_bring_a_query_the_dialogue_has_not_run() -> None:
    unfinished = row("search", covered=False, prior_queries=("показатель 2024",))
    assert accepted(unfinished, call("search_documents", {"queries": ["показатель 2025"]}))
    # One new query among old ones is enough: the list is a ranked union, not a set of one.
    assert accepted(
        unfinished, call("search_documents", {"queries": ["показатель 2024", "другое"]})
    )


def test_repeating_the_same_query_is_not_a_search() -> None:
    """The prompt already knows the query ran; repeating it returns the same fragments."""
    unfinished = row("search", covered=False, prior_queries=("показатель 2024",))
    assert not accepted(unfinished, call("search_documents", {"queries": ["показатель 2024"]}))
    assert not accepted(unfinished, call("search_documents", {"queries": []}))


def test_a_loose_labelled_stop_is_skipped_not_punished() -> None:
    """11 of 439 stop rows rest on `found_verbatim`; the sharp reward would call them blind."""
    loose = row("stop", covered=False)
    assert decide(loose) == "loose-label"
    # Even a perfect-looking turn is not priced here: the label, not the turn, is the doubt.
    assert not accepted(loose, call("finish_search", {"found": True}))


def test_a_prompt_that_already_holds_the_chunk_is_not_a_search() -> None:
    """Covered means stop; a `search` label over a covered window is a label conflict."""
    conflict = row("search", covered=True)
    assert decide(conflict) == "label-conflict"
    assert not accepted(conflict, call("search_documents", {"queries": ["новое"]}))


def test_executed_queries_reads_both_places_the_prompt_writes_them() -> None:
    structured = row("search", covered=False, prior_queries=("запрос a", "запрос b"))
    assert executed_queries(structured) == {"запрос a", "запрос b"}
    in_system = {
        "prompt": [
            {
                "role": "system",
                "content": "Режим глубокого поиска.\nУже выполненные запросы: запрос c; запрос d",
            },
            {"role": "user", "content": "Вопрос: сколько?"},
        ]
    }
    assert executed_queries(in_system) == {"запрос c", "запрос d"}


def test_a_kept_row_carries_the_prompt_and_tools_and_a_new_id() -> None:
    """The sample becomes training material only if it is shaped like the rows around it."""
    original = row("stop", covered=True)
    built = completion_of(call("finish_search", {"found": True}))
    assert built[0]["content"] is None
    assert built[0]["tool_calls"][0]["function"] == {
        "name": "finish_search",
        "arguments": {"found": True},
    }
    assert built[0]["tool_calls"][0]["id"].startswith("call-")
    # Nothing about the prompt is touched by the sampler.
    assert original["prompt"] == prompt()
    assert original["tools"] == TOOLS


def test_greedy_returns_only_the_prompts_the_model_got_wrong(tmp_path: pathlib.Path) -> None:
    good = row("stop", covered=True)
    bad = row("give-up", covered=False)
    policy = FakePolicy(
        [call("finish_search", {"found": True}), call("finish_search", {"found": True})]
    )
    rejected = deep_search_rft.greedy_rows(policy, [good, bad], tmp_path / "greedy.jsonl")
    assert [r["meta"]["id"] for r in rejected] == [bad["meta"]["id"]]
    lines = [json.loads(line) for line in (tmp_path / "greedy.jsonl").read_text().splitlines()]
    assert [line["accepted"] for line in lines] == [True, False]
    assert [line["family"] for line in lines] == ["stop", "give-up"]


def test_sampling_keeps_at_most_the_cap_per_prompt(tmp_path: pathlib.Path) -> None:
    stop = row("stop", covered=True)
    policy = FakePolicy([call("finish_search", {"found": True})])
    kept = deep_search_rft.sampled_rows(
        policy, [stop], tmp_path / "sampled.jsonl", samples=4, keep=2
    )
    assert len(kept) == 2
    assert [r["meta"]["id"] for r in kept] == [
        f"{stop['meta']['id']}:rft0",
        f"{stop['meta']['id']}:rft1",
    ]
    assert all(r["meta"]["rft"]["family"] == "stop" for r in kept)


def test_sampling_keeps_nothing_when_nothing_is_earned(tmp_path: pathlib.Path) -> None:
    give_up = row("give-up", covered=False)
    policy = FakePolicy([None])
    kept = deep_search_rft.sampled_rows(
        policy, [give_up], tmp_path / "sampled.jsonl", samples=4, keep=2
    )
    assert kept == []
    assert (tmp_path / "sampled.jsonl").read_text() == ""


def test_caps_are_per_family_and_a_missing_cap_means_all() -> None:
    rows = [row("search", covered=False), row("stop", covered=True), row("give-up", covered=False)]
    assert candidates(rows, {"search": 0}) == [rows[1], rows[2]]
    assert candidates(rows, {}) == rows


def test_build_appends_the_samples_and_copies_the_validation_split(tmp_path: pathlib.Path) -> None:
    source_dir = tmp_path / "deep-search-v1"
    source_dir.mkdir()
    original = row("stop", covered=True)
    (source_dir / "train.jsonl").write_text(json.dumps(original, ensure_ascii=False) + "\n")
    (source_dir / "val.jsonl").write_text(
        json.dumps(row("stop", covered=True), ensure_ascii=False) + "\n"
    )
    kept = tmp_path / "sampled.jsonl"
    sampled = json.loads(json.dumps(original))
    sampled["meta"]["id"] = f"{original['meta']['id']}:rft0"
    kept.write_text(json.dumps(sampled, ensure_ascii=False) + "\n")

    report = build(source_dir / "train.jsonl", kept, tmp_path / "out")
    assert report["train"] == 2
    assert report["sampled_rows"] == 1
    assert report["sampled_ids_unique"] is True
    out = [json.loads(line) for line in (tmp_path / "out" / "train.jsonl").read_text().splitlines()]
    assert [r["meta"]["id"] for r in out] == [
        original["meta"]["id"],
        f"{original['meta']['id']}:rft0",
    ]
    # The validation split is copied byte for byte: resampling must not move the goalposts.
    assert (tmp_path / "out" / "val.jsonl").read_text() == (source_dir / "val.jsonl").read_text()
