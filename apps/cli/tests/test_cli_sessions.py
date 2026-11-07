"""`ocrrag sessions`: the journal is readable with no pipeline at all (ADR-0026)."""

from __future__ import annotations

import pytest
from support import Harness


@pytest.fixture
def world(harness: Harness) -> tuple[Harness, str]:
    harness.write("act.txt", "Акт подписан директором. Оплата произведена.")
    assert harness.run("index", str(harness.tmp / "act.txt")).code == 0
    root = str(harness.sessions)
    for session_id, question in (("s1", "кто подписал"), ("s2", "а оплата?"), ("s3", "а штраф?")):
        assert harness.run("ask", question, "--session", session_id, "--sessions", root).code == 0
    return harness, root


def test_list_pages_with_a_cursor(world: tuple[Harness, str]) -> None:
    harness, root = world

    first = harness.run(
        "sessions", "list", "--limit", "2", "--sessions", root, "--json", with_spec=False
    )
    cursor = first.body["next_before"]
    second = harness.run(
        "sessions",
        "list",
        "--limit",
        "2",
        "--before",
        cursor,
        "--sessions",
        root,
        "--json",
        with_spec=False,
    )

    assert [item["session_id"] for item in first.body["sessions"]] == ["s3", "s2"]
    assert cursor == "s2"
    assert [item["session_id"] for item in second.body["sessions"]] == ["s1"]
    assert second.body["next_before"] is None


def test_list_filters_by_the_printed_name(world: tuple[Harness, str]) -> None:
    harness, root = world

    payload = harness.run(
        "sessions", "list", "--query", "оплата", "--sessions", root, "--json", with_spec=False
    ).body

    assert [item["session_id"] for item in payload["sessions"]] == ["s2"]


def test_show_prints_the_transcript(world: tuple[Harness, str]) -> None:
    harness, root = world

    result = harness.run("sessions", "show", "s1", "--sessions", root, with_spec=False)

    assert result.code == 0
    assert "you> кто подписал" in result.out
    assert "rag> " in result.out
    assert "Акт подписан директором." in result.out


def test_show_verbose_adds_the_steps(world: tuple[Harness, str]) -> None:
    harness, root = world

    plain = harness.run("sessions", "show", "s1", "--sessions", root, with_spec=False)
    verbose = harness.run("sessions", "show", "s1", "--sessions", root, "-v", with_spec=False)

    assert "step 1" not in plain.out
    assert "step 1 tool_search" in verbose.out


def test_show_json_is_the_session_detail(world: tuple[Harness, str]) -> None:
    harness, root = world

    payload = harness.run(
        "sessions", "show", "s1", "--sessions", root, "--json", with_spec=False
    ).body

    assert payload["version"] == 1
    assert payload["session"]["session_id"] == "s1"
    assert payload["messages"][0]["role"] == "user"
    assert payload["messages"][-1]["role"] == "assistant"


def test_rename_changes_the_name_the_list_prints(world: tuple[Harness, str]) -> None:
    harness, root = world

    renamed = harness.run(
        "sessions", "rename", "s1", "про акт", "--sessions", root, with_spec=False
    )
    listed = harness.run("sessions", "list", "--sessions", root, "--json", with_spec=False).body

    assert renamed.code == 0
    assert "renamed s1 -> про акт" in renamed.out
    assert {item["session_id"]: item["title"] for item in listed["sessions"]}["s1"] == "про акт"


def test_rm_asks_first(world: tuple[Harness, str]) -> None:
    harness, root = world

    refused = harness.run("sessions", "rm", "s1", "--sessions", root, with_spec=False)
    listed = harness.run("sessions", "list", "--sessions", root, "--json", with_spec=False).body

    assert refused.code == 2
    assert "--yes" in refused.err
    assert "s1" in [item["session_id"] for item in listed["sessions"]]


def test_rm_with_yes_deletes_the_journal(world: tuple[Harness, str]) -> None:
    harness, root = world

    removed = harness.run("sessions", "rm", "s1", "--sessions", root, "--yes", with_spec=False)
    listed = harness.run("sessions", "list", "--sessions", root, "--json", with_spec=False).body

    assert removed.code == 0
    assert "deleted s1" in removed.out
    assert "s1" not in [item["session_id"] for item in listed["sessions"]]


def test_a_missing_session_is_a_runtime_failure_without_a_traceback(
    world: tuple[Harness, str],
) -> None:
    harness, root = world

    result = harness.run("sessions", "show", "nope", "--sessions", root, with_spec=False)

    assert result.code == 1
    assert "not found" in result.err
    assert "Traceback" not in result.err
