"""A live turn: what streams to stdout, what narrates on stderr, what `--jsonl` carries."""

from __future__ import annotations

import json

from support import Harness


def _indexed(harness: Harness) -> None:
    document = harness.write("act.txt", "Акт подписан директором.")
    assert harness.run("index", str(document)).code == 0


def test_the_answer_streams_without_being_printed_twice(harness: Harness) -> None:
    _indexed(harness)

    result = harness.run("ask", "кто подписал")

    before_citations = result.out.partition("citations:")[0]
    assert before_citations.count("Акт подписан директором.") == 1
    assert "citations:" in result.out


def test_no_stream_prints_the_answer_once_at_the_end(harness: Harness) -> None:
    _indexed(harness)

    result = harness.run("ask", "кто подписал", "--no-stream")

    before_citations = result.out.partition("citations:")[0]
    assert before_citations.count("Акт подписан директором.") == 1
    assert "citations:" in result.out


def test_steps_and_hits_are_silent_until_asked_for(harness: Harness) -> None:
    _indexed(harness)

    plain = harness.run("ask", "кто подписал")
    shown = harness.run("ask", "кто подписал", "--show-steps", "--show-hits")

    assert "step 1" not in plain.err
    assert "step 1 tool_search" in shown.err
    assert "fragments" in shown.err
    assert "[1] " in shown.err
    assert "step 1" not in shown.out, "narration never lands on stdout"


def test_verbose_shows_the_footer_on_stderr(harness: Harness) -> None:
    _indexed(harness)

    result = harness.run("ask", "кто подписал", "-v")

    assert "pipeline " in result.err
    assert "1 citation" in result.err
    assert "1 step" in result.err
    assert "pipeline " not in result.out


def test_json_does_not_stream_and_returns_one_object(harness: Harness) -> None:
    _indexed(harness)

    result = harness.run("ask", "кто подписал", "--json")

    payload = json.loads(result.out)
    assert payload["version"] == 1
    assert payload["answer"]["text"] == "Акт подписан директором."
    assert payload["elapsed_ms"] >= 0


def test_jsonl_streams_the_turn_as_events(harness: Harness) -> None:
    _indexed(harness)

    result = harness.run("ask", "кто подписал", "--jsonl")

    events = [json.loads(line) for line in result.out.splitlines()]
    names = [event["event"] for event in events]
    assert names[0] == "step"
    assert names[1] == "hits"
    assert "delta" in names
    assert names[-1] == "answer"
    assert events[-1]["answer"]["citations"]
    assert "".join(event["text"] for event in events if event["event"] == "delta") == (
        "Акт подписан директором."
    )


def test_json_and_jsonl_cannot_be_combined(harness: Harness) -> None:
    result = harness.run("ask", "кто подписал", "--json", "--jsonl")

    assert result.code == 2
    assert "two shapes" in result.err


def test_jsonl_with_a_session_names_it_in_the_answer_event(harness: Harness) -> None:
    _indexed(harness)

    result = harness.run(
        "ask",
        "кто подписал",
        "--session",
        "s1",
        "--sessions",
        str(harness.sessions),
        "--jsonl",
    )

    final = json.loads(result.out.splitlines()[-1])
    assert final["session"] == "s1"
