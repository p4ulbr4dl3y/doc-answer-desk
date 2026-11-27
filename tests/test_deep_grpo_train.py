"""The GRPO trainer's row selection decides what the policy learns, so it is pinned here.

Training this needs a GPU and a live environment; choosing rows does not. The two things that
can silently ruin a run - a set of only final answers, and a prompt that no longer fits the card
- are decided in `load_rows`, which is pure.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
from typing import Any

REPO = pathlib.Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("deep_grpo_train", REPO / "labs/deep_grpo_train.py")
if SPEC is None or SPEC.loader is None:
    raise ImportError("cannot load labs/deep_grpo_train.py")
TRAIN = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(TRAIN)


class FakeTokenizer:
    """Renders every message as its content, and counts characters as tokens."""

    def apply_chat_template(self, prompt: list[dict], **_: Any) -> str:
        return "\n".join(str(message.get("content") or "") for message in prompt)

    def __call__(self, text: str, **_: Any) -> dict[str, list[int]]:
        return {"input_ids": [0] * len(text)}


def row(query: str, *, turn: str, padding: int = 0) -> dict:
    return {
        "prompt": [
            {"role": "system", "content": "s"},
            {"role": "user", "content": query + "x" * padding},
        ],
        "meta": {"query": query, "reference": "38,7", "turn": turn},
    }


def write(tmp_path: pathlib.Path, rows: list[dict]) -> pathlib.Path:
    path = tmp_path / "train.jsonl"
    path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in rows))
    return path


def test_rows_without_a_reference_never_reach_training(tmp_path: pathlib.Path) -> None:
    path = write(
        tmp_path,
        [
            row("c1", turn="tool_call"),
            {"prompt": [{"role": "user", "content": "q"}], "meta": {"query": "q", "turn": "final"}},
        ],
    )
    assert [
        item["meta"]["query"] for item in TRAIN.load_rows(path, FakeTokenizer(), 0, 10_000)
    ] == ["c1"]


def test_calls_and_answers_alternate_so_the_policy_learns_both(tmp_path: pathlib.Path) -> None:
    path = write(
        tmp_path,
        [row("c1", turn="tool_call"), row("c2", turn="tool_call"), row("f1", turn="final")],
    )
    picked = TRAIN.load_rows(path, FakeTokenizer(), 0, 10_000)
    assert [item["meta"]["turn"] for item in picked] == ["tool_call", "final", "tool_call"]
    assert all("_text" in item for item in picked)


def test_a_prompt_over_the_limit_is_skipped_not_truncated(tmp_path: pathlib.Path) -> None:
    path = write(tmp_path, [row("long", turn="final", padding=500), row("short", turn="final")])
    picked = TRAIN.load_rows(path, FakeTokenizer(), 0, 100)
    assert [item["meta"]["query"] for item in picked] == ["short"]


def test_limit_stops_the_mix(tmp_path: pathlib.Path) -> None:
    path = write(tmp_path, [row(f"c{index}", turn="tool_call") for index in range(5)])
    assert len(TRAIN.load_rows(path, FakeTokenizer(), 2, 10_000)) == 2


def test_a_search_that_brings_a_new_chunk_is_not_scored_as_a_repeat() -> None:
    """The trainer's turn must carry what the prompt showed, not what the search added.

    Passing the union made the observation a subset of itself, so `search_repeated` (-0.2) fired
    on every search and `search_found` could never fire: the pilot scored -0.2 with zero spread
    on every group and learned nothing while looking healthy.
    """
    import sys

    sys.path.insert(0, str(REPO / "labs"))
    from deep_reward import score

    shown = frozenset({"aaaaaaaabbbbbbbb"})
    observation = "[ccccccccdddddddd] document=x pages=0-1\nвыручка 38,7 млрд руб."
    turn = TRAIN.tool_turn(
        "<tool_call>{'name': 'search_documents'}</tool_call>", observation, shown
    )
    assert turn.seen_ids == shown
    result = score(turn, reference="38,7", category="", fact_visible=False)
    assert result.terms["search_repeated"] == 0
    assert result.terms["search_found"] > 0
