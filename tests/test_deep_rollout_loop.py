"""The rollout loop is what the product does; the eval only watches it.

`run_one` takes the policy and the environment as arguments, so the loop can be driven with a
scripted model and a fake tool. That is the only way to test the two things that decide a
number - how many times the tool runs, and which window the scorer sees - without a GPU and a
live retriever.
"""

from __future__ import annotations

import importlib.util
import pathlib
from dataclasses import dataclass

REPO = pathlib.Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "deep_rollout_eval", REPO / "labs/deep_rollout_eval.py"
)
if SPEC is None or SPEC.loader is None:
    raise ImportError("cannot load labs/deep_rollout_eval.py")
EVAL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EVAL)

CHUNK = "0123456789abcdef"


@dataclass
class FakeObservation:
    text: str
    ids: tuple[str, ...]
    duplicate: bool = False


class FakeEnv:
    def __init__(
        self, text: str = f"[{CHUNK}] document=a страницы=3\nСтавка 38,7 процента."
    ) -> None:
        self.text = text
        self.calls: list[list[str]] = []

    def call(self, queries, *, seen_ids=(), anchor="", **_: object) -> FakeObservation:
        self.calls.append(list(queries))
        return FakeObservation(text=self.text, ids=(CHUNK,))


class ScriptedPolicy:
    """Replies in order; the last reply repeats if the loop asks again."""

    def __init__(self, replies: list[dict]) -> None:
        self.replies = replies
        self.asked = 0

    def reply(self, messages, tools, kwargs) -> dict:
        reply = self.replies[min(self.asked, len(self.replies) - 1)]
        self.asked += 1
        return reply


def row(*, fact_elsewhere: bool = True) -> dict:
    return {
        "prompt": [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "Вопрос: какая ставка?"},
        ],
        "meta": {
            "query": "какая ставка?",
            "reference": "38,7",
            "category": "refusal-empty",
            "fact_elsewhere": fact_elsewhere,
        },
        "tools": [{"type": "function", "function": {"name": "search_documents"}}],
    }


def call(query: str = "ставка") -> dict:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call-1",
                "type": "function",
                "function": {"name": "search_documents", "arguments": {"queries": [query]}},
            }
        ],
    }


def test_a_search_is_executed_and_the_answer_cites_the_chunk_it_was_shown() -> None:
    policy = ScriptedPolicy([call(), {"role": "assistant", "content": f"38,7 процента [{CHUNK}]."}])
    env = FakeEnv()
    result = EVAL.run_one(policy, env, row(), max_steps=4, max_tool_calls=6)
    assert env.calls == [["ставка"]]
    assert result["found"] is True
    assert result["citations_valid"] is True
    assert result["steps"] == 2
    assert result["tool_calls"] == 1


def test_the_tool_budget_is_enforced_and_reported() -> None:
    policy = ScriptedPolicy([call()])
    env = FakeEnv()
    result = EVAL.run_one(policy, env, row(), max_steps=2, max_tool_calls=1)
    assert len(env.calls) == 1
    assert result["tool_calls"] == 1
    assert result["refused"] is False
    assert result["found"] is False


def test_a_citation_to_a_chunk_that_was_never_shown_is_not_valid() -> None:
    unseen = "fedcba9876543210"
    policy = ScriptedPolicy([{"role": "assistant", "content": f"38,7 процента [{unseen}]."}])
    env = FakeEnv()
    result = EVAL.run_one(policy, env, row(), max_steps=2, max_tool_calls=6)
    assert result["found"] is False
    assert result["citations_valid"] is False


def test_a_refusal_without_a_search_is_still_a_refusal() -> None:
    policy = ScriptedPolicy([{"role": "assistant", "content": "ОТКАЗ: в документах нет ставки."}])
    env = FakeEnv()
    result = EVAL.run_one(policy, env, row(fact_elsewhere=False), max_steps=2, max_tool_calls=6)
    assert result["refused"] is True
    assert result["found"] is False
    assert not env.calls


def test_a_dead_server_is_an_error_not_an_empty_result() -> None:
    class Dead:
        def call(self, *args: object, **kwargs: object) -> None:
            raise TimeoutError("no answer")

    policy = ScriptedPolicy([call()])
    result = EVAL.run_one(policy, Dead(), row(), max_steps=2, max_tool_calls=6)
    assert "error" in result
    assert result["query"] == "какая ставка?"
