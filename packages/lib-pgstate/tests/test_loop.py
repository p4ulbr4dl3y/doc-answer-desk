"""psycopg's async pool needs a selector loop; Windows starts a proactor one by default."""

from __future__ import annotations

import asyncio
import sys

import pytest
from ocrrag_lib_pgstate import anyio_backend_options, loop_factory


def test_windows_gets_a_selector_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    assert loop_factory() is asyncio.SelectorEventLoop
    assert anyio_backend_options() == {"loop_factory": asyncio.SelectorEventLoop}


def test_other_platforms_keep_the_runtime_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert loop_factory() is None
    assert anyio_backend_options() == {}
