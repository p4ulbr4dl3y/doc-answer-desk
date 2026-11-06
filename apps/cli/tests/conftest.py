"""Fixtures: one harness per spec shape, sharing the helpers in `support`."""

from __future__ import annotations

from pathlib import Path

import pytest
from support import CORPUS_SPEC, RETRIEVAL_SPEC, SPEC, Harness, make_registry


@pytest.fixture
def harness(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Harness:
    """The default pipeline: fakes for every port, an answerer that streams."""
    world = Harness(tmp_path, capsys, SPEC)
    world.registry = make_registry()
    return world


@pytest.fixture
def retrieval_harness(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Harness:
    """A spec with no answerer: the CLI must say what it cannot do."""
    world = Harness(tmp_path, capsys, RETRIEVAL_SPEC)
    world.registry = make_registry()
    return world


@pytest.fixture
def corpus_harness(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Harness:
    world = Harness(tmp_path, capsys, CORPUS_SPEC)
    world.registry = make_registry({"act.txt": "Акт подписан.".encode(), "b.txt": b"policy"})
    return world
