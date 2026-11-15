"""Two domains on one ledger: the promises are the domain's, the mechanism is shared.

ADR-0120 split the queue into `ingest` and `turn` without splitting the ledger. What this
file asserts is the part a caller can see: a turn names no files, the queue list is one
domain at a time, and a question waiting for its answer does not spend the ingest budget.
The window and pruning rules are checked against both backends in `jobs_conformance`.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import anyio
import pytest
from ocrrag_core import Answer, AnswerOptions, Hit, Registry
from ocrrag_core.testing import FakeAnswerer, FakeChunker, FakeEmbedder, FakeOcr, FakeStore
from ocrrag_services import LOCAL_PRINCIPAL, ChatService, IngestReport, PipelineService
from ocrrag_services.jobs import (
    AskTurn,
    Job,
    JobDomain,
    JobKind,
    JobRegistry,
    JobState,
)
from ocrrag_services.jobs import registry as registry_module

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


class _GatedAnswerer(FakeAnswerer):
    """Answers only when the test lets it, so a turn stays running meanwhile."""

    def __init__(self) -> None:
        super().__init__()
        self.entered = anyio.Event()
        self.gate = anyio.Event()

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        self.entered.set()
        await self.gate.wait()
        return await super().answer(query, hits, opts)


def _plugins(answerer: FakeAnswerer) -> Registry:
    plugins = Registry()
    plugins.register_instance("ocr", FakeOcr())
    plugins.register_instance("chunker", FakeChunker())
    plugins.register_instance("embedder", FakeEmbedder())
    plugins.register_instance("store", FakeStore())
    plugins.register_instance("answerer", answerer)
    return plugins


async def _pipeline(tmp_path: Path, answerer: FakeAnswerer) -> PipelineService:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    return await PipelineService.open(spec, registry=_plugins(answerer))


def _quick_ingest(calls: list[str], done: anyio.Event | None = None) -> Any:
    """An ingest that finishes at once: the test is about admission, not reading."""

    async def _scan(principal: Any, uri: str, **_: Any) -> IngestReport:
        calls.append(uri)
        if done is not None:
            done.set()
        return IngestReport(
            namespace="default", document_id=f"doc-{uri}", source=uri, pages=1, chunks=1
        )

    return _scan


def test_a_turn_names_no_files() -> None:
    """The question lives in the turn payload; `targets` stays a file list (ADR-0120 §1)."""
    turn = Job(
        id="turn-1",
        principal=LOCAL_PRINCIPAL,
        turn=AskTurn(session_id="s1", query="что в акте?"),
    )

    assert turn.domain is JobDomain.turn
    assert turn.kind is JobKind.ask
    assert turn.targets == (), "a question is not a file name"

    ingest = Job(id="ingest-1", principal=LOCAL_PRINCIPAL, paths=("/tmp/one.pdf",))
    assert ingest.domain is JobDomain.ingest
    assert ingest.targets == ("/tmp/one.pdf",)


async def test_the_queue_list_is_one_domain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answerer = _GatedAnswerer()
    async with anyio.create_task_group() as tasks:
        pipeline = await _pipeline(tmp_path, answerer)
        monkeypatch.setattr(pipeline, "ingest_source", _quick_ingest([]))
        chat = ChatService.attach(pipeline, tmp_path / "sessions")
        registry = await JobRegistry.open(pipeline, tasks, root=tmp_path / "jobs", chat=chat)

        ingest = await registry.submit(LOCAL_PRINCIPAL, sources=("scan",))
        turn = await registry.submit_turn(LOCAL_PRINCIPAL, session_id="s1", query="раз?")
        await answerer.entered.wait()

        queue = {job.id for job in await registry.list(LOCAL_PRINCIPAL)}
        assert queue == {ingest.id}, "the document queue never carries a question"
        turns = {job.id for job in await registry.list(LOCAL_PRINCIPAL, domain=JobDomain.turn)}
        assert turns == {turn.id}
        # A kind filter narrows inside a domain; a turn kind is not a member of it.
        assert await registry.list(LOCAL_PRINCIPAL, kinds=(JobKind.upload,)) == ()
        assert await registry.list(LOCAL_PRINCIPAL, kinds=(JobKind.sources,))

        answerer.gate.set()
        tasks.cancel_scope.cancel()


async def test_a_question_does_not_spend_the_ingest_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A waiting answer used to count against `MAX_PENDING_JOBS` (ADR-0120 §3).

    With one document allowed in the queue, a person who asked a question could not queue
    a file at all: the count was over the whole ledger, so the turn filled the budget a
    document was waiting for.
    """
    monkeypatch.setattr(registry_module, "MAX_PENDING_JOBS", 1)
    calls: list[str] = []
    read = anyio.Event()
    answerer = _GatedAnswerer()
    async with anyio.create_task_group() as tasks:
        pipeline = await _pipeline(tmp_path, answerer)
        monkeypatch.setattr(pipeline, "ingest_source", _quick_ingest(calls, read))
        chat = ChatService.attach(pipeline, tmp_path / "sessions")
        registry = await JobRegistry.open(pipeline, tasks, root=tmp_path / "jobs", chat=chat)

        turn = await registry.submit_turn(LOCAL_PRINCIPAL, session_id="s1", query="раз?")
        await answerer.entered.wait()
        running = await registry.get(turn.id)
        assert running is not None
        assert running.state is JobState.running

        # The queue is empty of documents, so this file is admitted although one turn runs.
        ingest = await registry.submit(LOCAL_PRINCIPAL, sources=("scan",))
        assert await registry.get(ingest.id) is not None
        with anyio.fail_after(5):
            await read.wait()
        assert calls == ["scan"], "the document was actually accepted and read"

        answerer.gate.set()
        tasks.cancel_scope.cancel()
