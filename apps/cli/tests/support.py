"""A fake pipeline, a spec on disk and one runner: the CLI suite's whole world.

The adapter is tested the way a person uses it - through `main(argv)` - with a shared
registry so several invocations see one store, one journal and one index. `Harness.run`
returns the exit code, both streams and the parsed JSON, because those are the contract.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from ocrrag_cli import main
from ocrrag_core import Answer, AnswerDelta, Citation, HitsFound, Registry, StepStarted
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)

SPEC = """
version: "2"
corpus: test
corpus_version: v1
stages:
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""

# No answerer: `doctor` must report a retrieval-only pipeline and `ask` must say why it cannot.
RETRIEVAL_SPEC = """
version: "2"
corpus: test
corpus_version: v1
stages:
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
"""

CORPUS_SPEC = """
version: "2"
corpus: test
corpus_version: v1
options:
  chunk: {min_tokens: 1}
stages:
  - {port: connector, plugin: fake}
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""


class StreamingAnswerer(FakeAnswerer):
    """A fake that narrates: one step, two fragments, then the answer in three deltas."""

    name = "fake"

    async def answer(self, query: str, hits: Sequence[Any], opts: Any) -> Answer:
        fragments = tuple(
            Citation(
                document_id=hit.chunk.document_id,
                chunk_id=hit.chunk.id,
                page_from=hit.chunk.page_from,
                page_to=hit.chunk.page_to,
                snippet=hit.chunk.text[:40],
                source=hit.source,
            )
            for hit in hits[:2]
        )
        if opts.progress is not None:
            opts.progress(StepStarted(step=1, kind="tool_search", query=query))
            opts.progress(HitsFound(step=1, query=query, hits=fragments, duration_ms=7))
            for piece in ("Акт ", "подписан ", "директором."):
                opts.progress(AnswerDelta(text=piece))
        return Answer(text="Акт подписан директором.", citations=fragments, refused=False)


class RefusingAnswerer(FakeAnswerer):
    """Says no, explicitly: the CLI must print that verdict, not only the sentence."""

    name = "fake"

    async def answer(self, query: str, hits: Sequence[Any], opts: Any) -> Answer:
        return Answer(text="В корпусе нет ответа.", refused=True)


@dataclass
class Result:
    code: int
    out: str
    err: str

    @property
    def body(self) -> dict[str, Any]:
        """The parsed `--json` object on stdout."""
        return json.loads(self.out)

    @property
    def lines(self) -> list[str]:
        return self.out.splitlines()


class Harness:
    """One spec, one registry, many invocations - the shell a test pretends to be."""

    def __init__(self, tmp_path: Path, capsys: pytest.CaptureFixture[str], spec: str) -> None:
        self.tmp = tmp_path
        self.capsys = capsys
        self.spec = tmp_path / "pipeline.yaml"
        self.spec.write_text(spec, encoding="utf-8")
        self.sessions = tmp_path / "sessions"
        self.registry = Registry()

    def answer_with(self, answerer: Any) -> None:
        self.registry.register_instance("answerer", answerer)

    def run(self, *args: str, with_spec: bool = True) -> Result:
        argv = list(args)
        if with_spec and "--spec" not in argv:
            argv.extend(["--spec", str(self.spec)])
        code = main(argv, registry=self.registry)
        captured = self.capsys.readouterr()
        return Result(code=code, out=captured.out, err=captured.err)

    def index(self, *paths: Path) -> Result:
        return self.run("index", *(str(path) for path in paths), "--json")

    def document_id(self) -> str:
        return str(self.index(self.tmp / "act.txt").body["documents"][0]["document_id"])

    def write(self, name: str, text: str) -> Path:
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return path


def _base_registry(docs: dict[str, bytes] | None = None) -> Registry:
    registry = Registry()
    if docs is not None:
        registry.register_instance("connector", FakeConnector(docs))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", StreamingAnswerer())
    return registry


def make_registry(docs: dict[str, bytes] | None = None) -> Registry:
    """The default world: fakes for every port, an answerer that streams."""
    return _base_registry(docs)
