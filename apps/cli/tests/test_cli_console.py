"""The writer itself: progress only on a terminal, colour only when allowed, JSON failures."""

from __future__ import annotations

import io

import pytest
from ocrrag_cli.console import Console


def _console(**kwargs: object) -> Console:
    return Console(
        out=io.StringIO(),
        err=io.StringIO(),
        interactive=True,
        color=False,
        **kwargs,  # type: ignore[arg-type]
    )


def test_a_pipe_gets_no_status_line() -> None:
    quiet_pipe = Console(out=io.StringIO(), err=io.StringIO(), interactive=False)

    quiet_pipe.status("thinking...")

    assert quiet_pipe.err.getvalue() == ""


def test_a_terminal_status_is_rewritten_in_place() -> None:
    console = _console()

    console.status("one")
    console.status("two")
    console.clear_status()

    written = console.err.getvalue()
    assert "one" in written
    assert written.count("\r") >= 2, "a status line is erased, not appended"


def test_quiet_suppresses_narration_but_not_the_result() -> None:
    console = _console(quiet=True)

    console.note("noise")
    console.line("result")

    assert console.err.getvalue() == ""
    assert console.out.getvalue() == "result\n"


def test_colour_is_off_when_the_terminal_is_dumb(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TERM", "dumb")

    assert Console(interactive=True, out=io.StringIO(), err=io.StringIO()).color is False


def test_no_color_environment_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TERM", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")

    assert Console(interactive=True, out=io.StringIO(), err=io.StringIO()).color is False


def test_a_json_failure_is_a_json_line_on_stderr() -> None:
    console = _console(json_mode=True)

    console.fail("config", "no spec")

    assert console.out.getvalue() == ""
    assert '"kind": "config"' in console.err.getvalue()


def test_a_human_failure_is_one_line() -> None:
    console = _console()

    console.fail("runtime", "boom")

    assert console.err.getvalue() == "ocrrag: boom\n"


def test_events_are_only_for_jsonl() -> None:
    json_console = _console(json_mode=True)
    jsonl_console = _console(jsonl=True)

    json_console.event("step", {"step": 1})
    jsonl_console.event("step", {"step": 1})

    assert json_console.out.getvalue() == ""
    assert '"event": "step"' in jsonl_console.out.getvalue()


def test_confirmation_reads_only_an_explicit_yes(monkeypatch: pytest.MonkeyPatch) -> None:
    console = _console()

    monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))
    assert console.ask("delete?") is False

    monkeypatch.setattr("sys.stdin", io.StringIO("yes\n"))
    assert console.ask("delete?") is True
