"""Where the run looks: precedence, the error when nothing is found, and `--version`."""

from __future__ import annotations

from pathlib import Path

import pytest
from ocrrag_cli import main, version
from support import SPEC, Harness


def test_spec_can_come_from_the_environment(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OCRAG_SPEC", str(harness.spec))

    result = harness.run("doctor", with_spec=False)

    assert result.code == 0
    assert "(--spec)" not in result.out
    assert "(OCRAG_SPEC)" in result.out


def test_the_flag_beats_the_environment(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("OCRAG_SPEC", str(tmp_path / "nowhere.yaml"))

    result = harness.run("doctor")

    assert result.code == 0, "--spec must win over a broken OCRAG_SPEC"
    assert "(--spec)" in result.out


def test_a_missing_spec_says_what_was_tried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("OCRAG_SPEC", raising=False)
    monkeypatch.chdir(tmp_path)

    code = main(["doctor"])
    captured = capsys.readouterr()

    assert code == 2
    assert "OCRAG_SPEC" in captured.err
    assert "configs/pipeline/default.yaml" in captured.err
    assert captured.out == ""


def test_the_checked_in_default_spec_is_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = tmp_path / "configs" / "pipeline" / "default.yaml"
    spec.parent.mkdir(parents=True)
    spec.write_text(SPEC, encoding="utf-8")
    monkeypatch.delenv("OCRAG_SPEC", raising=False)
    monkeypatch.chdir(tmp_path)

    from support import make_registry

    code = main(["doctor"], registry=make_registry())
    captured = capsys.readouterr()

    assert code == 0
    assert "(default)" in captured.out


def test_the_journal_root_can_come_from_the_environment(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OCRAG_SESSIONS", str(harness.tmp / "journals"))

    result = harness.run("sessions", with_spec=False)

    assert result.code == 0
    assert "no sessions" in result.out
    assert "journals" in harness.run("doctor").out


def test_version_is_a_plain_number() -> None:
    assert version()
    assert "+" in version() or version()[0].isdigit()


def test_version_flag_prints_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["--version"])

    assert raised.value.code == 0
    assert capsys.readouterr().out.startswith("ocrrag ")


def test_help_lists_every_command(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["--help"])

    out = capsys.readouterr().out
    assert raised.value.code == 0
    for command in ("index", "search", "ask", "documents", "sources", "sessions", "doctor"):
        assert command in out


def test_global_flags_work_before_the_command(harness: Harness) -> None:
    """`ocrrag --json doctor` and `ocrrag doctor --json` are the same request."""
    harness.write("act.txt", "Акт подписан директором.")
    harness.run("index", str(harness.tmp / "act.txt"))

    result = harness.run("--json", "search", "акт")

    assert result.code == 0
    assert result.body["command"] == "search"


def test_the_spec_flag_works_before_the_command(harness: Harness) -> None:
    result = harness.run("--spec", str(harness.spec), "doctor", with_spec=False)

    assert result.code == 0
    assert "stage ocr: fake" in result.out


def test_a_parent_flag_survives_the_subcommand(harness: Harness) -> None:
    """`sessions --sessions DIR list` keeps DIR: the child must not reset a parsed value."""
    root = str(harness.tmp / "journals")

    result = harness.run("sessions", "--sessions", root, "list", with_spec=False)

    assert result.code == 0
    assert "no sessions" in result.out
