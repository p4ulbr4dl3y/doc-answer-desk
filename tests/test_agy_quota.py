"""The quota watcher has one job: tell a human, through an exit code, which failure happened.

It failed that job twice on 2026-11-04. The alarm fired for a banned teacher account but was
launched as `... | tail -40`, so the pipeline reported `tail`'s status and nobody was woken; and the
word list knew "quota" but not "has been disabled in this account for violation of Terms of
Service", so the ban was labelled SUSPECT - a category with no fix. Both are tested here.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
from typing import Any

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
WATCH = ROOT / "labs" / "agy_quota_watch.sh"


def quota_module() -> Any:
    spec = importlib.util.spec_from_file_location("agy_quota", ROOT / "labs" / "agy_quota.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["agy_quota"] = module
    spec.loader.exec_module(module)
    return module


def write_log(path: pathlib.Path, rows: list[dict]) -> pathlib.Path:
    with path.open("w", encoding="utf-8") as sink:
        for row in rows:
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def row(at: str, status: str = "ERROR", tail: str = "") -> dict:
    return {"at": at, "status": status, "stderr_tail": tail, "seconds": 1.0, "host": "f1"}


def run_check(log: pathlib.Path, minutes: int = 10) -> str:
    """The shell wrapper, because the exit code is the contract and only the script knows it."""
    # The Mac's PATH is the point of the test; the interpreter that runs pytest may live
    # outside it, so add `uv`'s own directory rather than widen the whole environment.
    uv = shutil.which("uv")
    path = "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    if uv:
        path = f"{path}:{os.path.dirname(uv)}"
    result = subprocess.run(
        ["bash", str(WATCH)],
        capture_output=True,
        text=True,
        env={
            "PATH": path,
            "HOME": str(pathlib.Path.home()),
            "WINDOW_MIN": str(minutes),
            "LIMIT": "4",
            "QUOTA_LOG": str(log),
        },
        cwd=str(ROOT),
        check=False,
    )
    return f"rc={result.returncode}\n{result.stdout}{result.stderr}"


@pytest.fixture
def log(tmp_path: pathlib.Path) -> pathlib.Path:
    return tmp_path / "shim.jsonl"


def test_a_banned_account_wakes_a_human(log: pathlib.Path) -> None:
    """The real line from 2026-11-04: no quota word anywhere in it."""
    write_log(
        log,
        [
            row(
                "2026-11-04T22:35:00",
                tail="agy status ERROR: This service has been disabled in this account for "
                "violation of Terms of Service. Please submit an appeal to continue using.",
            )
            for _ in range(6)
        ],
    )
    out = run_check(log)
    assert "rc=1" in out
    assert "BANNED" in out


def test_a_quota_is_not_a_ban(log: pathlib.Path) -> None:
    """Different fix and different urgency: waiting resolves one of them and not the other."""
    write_log(
        log,
        [row("2026-11-04T22:35:00", tail="429 resource_exhausted: quota") for _ in range(6)],
    )
    out = run_check(log)
    assert "rc=1" in out
    assert "QUOTA" in out
    assert "BANNED" not in out


def test_our_own_ssh_trouble_is_not_the_subscription(log: pathlib.Path) -> None:
    """A mux hop that failed on the Mac must not look like a teacher that stopped answering."""
    write_log(
        log,
        [
            row("2026-11-04T22:35:00", tail="error:mux_client_request_session: send fds failed"),
            row("2026-11-04T22:35:10", status="SUCCESS"),
        ],
    )
    out = run_check(log)
    assert "rc=0" in out
    assert "0 not SUCCESS" in out


def test_a_quiet_log_is_healthy(log: pathlib.Path) -> None:
    write_log(log, [row("2026-11-04T22:35:00", status="SUCCESS") for _ in range(3)])
    out = run_check(log)
    assert "rc=0" in out


def test_the_ban_counter_reads_the_tail_not_the_status(log: pathlib.Path) -> None:
    module = quota_module()
    rows = [
        row("2026-11-04T22:35:00", tail="PERMISSION_DENIED (code 403)"),
        row("2026-11-04T22:35:01", tail="quota"),
        row("2026-11-04T22:35:02", status="SUCCESS"),
    ]
    assert module.banned(rows) == 1
