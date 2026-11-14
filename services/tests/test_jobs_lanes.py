"""A question does not wait for somebody's documents (ADR-0118 §5).

One worker ran the queue in the order it was filled, so a turn asked behind a long ingest
answered when the ingest was over: the headroom a turn has at admission bought it a row,
not a worker. Ingest and turns are two lanes now — each still runs one job at a time.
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
from ocrrag_services.jobs import TERMINAL_STATES, Job, JobRegistry, JobState
from ocrrag_services.jobs.cluster import claim_loop
from ocrrag_services.jobs.store import FileLedger
from ocrrag_session_jsonl import AssistantMessage, SessionLog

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
    """Answers only when the test lets it, and counts how many turns are inside at once."""

    def __init__(self) -> None:
        super().__init__()
        self.gate = anyio.Event()
        self.entered = anyio.Event()
        self.inside = 0
        self.most = 0

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        self.inside += 1
        self.most = max(self.most, self.inside)
        self.entered.set()
        try:
            await self.gate.wait()
            return await super().answer(query, hits, opts)
        finally:
            self.inside -= 1


async def _pipeline(tmp_path: Path, answerer: FakeAnswerer) -> PipelineService:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    plugins = Registry()
    plugins.register_instance("ocr", FakeOcr())
    plugins.register_instance("chunker", FakeChunker())
    plugins.register_instance("embedder", FakeEmbedder())
    plugins.register_instance("store", FakeStore())
    plugins.register_instance("answerer", answerer)
    return await PipelineService.open(spec, registry=plugins)


class _SlowScan:
    """An ingest that reads one source for as long as the test holds the gate."""

    def __init__(self) -> None:
        self.entered = anyio.Event()
        self.gate = anyio.Event()

    async def __call__(self, principal: Any, uri: str, **_: Any) -> IngestReport:
        self.entered.set()
        await self.gate.wait()
        return IngestReport(
            namespace="default", document_id=f"doc-{uri}", source=uri, pages=1, chunks=1
        )


async def _settled(registry: JobRegistry, job_id: str) -> Job:
    with anyio.fail_after(10):
        while True:
            job = await registry.get(job_id)
            if job is not None and job.state in TERMINAL_STATES:
                return job
            await anyio.sleep(0.01)


async def test_a_turn_is_answered_while_an_ingest_is_still_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions = tmp_path / "sessions"
    scan = _SlowScan()
    async with anyio.create_task_group() as tasks:
        pipeline = await _pipeline(tmp_path, FakeAnswerer())
        monkeypatch.setattr(pipeline, "ingest_source", scan)
        chat = ChatService.attach(pipeline, sessions)
        registry = await JobRegistry.open(pipeline, tasks, root=tmp_path / "jobs", chat=chat)

        ingest = await registry.submit(LOCAL_PRINCIPAL, sources=("scan",))
        await scan.entered.wait()
        turn = await registry.submit_turn(LOCAL_PRINCIPAL, session_id="s1", query="что в акте?")

        answered = await _settled(registry, turn.id)
        still_reading = await registry.get(ingest.id)
        assert answered.state is JobState.done
        assert still_reading is not None
        assert still_reading.state is JobState.running, "the answer did not wait for the scan"

        scan.gate.set()
        assert (await _settled(registry, ingest.id)).state is JobState.done
        tasks.cancel_scope.cancel()

    events = await SessionLog(sessions).read("s1")
    assert isinstance(events[-1], AssistantMessage)
    assert events[-1].text


async def test_each_lane_still_runs_one_job_at_a_time(tmp_path: Path) -> None:
    answerer = _GatedAnswerer()
    async with anyio.create_task_group() as tasks:
        pipeline = await _pipeline(tmp_path, answerer)
        chat = ChatService.attach(pipeline, tmp_path / "sessions")
        registry = await JobRegistry.open(pipeline, tasks, root=tmp_path / "jobs", chat=chat)

        first = await registry.submit_turn(LOCAL_PRINCIPAL, session_id="s1", query="раз?")
        second = await registry.submit_turn(LOCAL_PRINCIPAL, session_id="s2", query="два?")
        await answerer.entered.wait()
        waiting = await registry.get(second.id)
        assert waiting is not None
        assert waiting.state is JobState.queued, "the second question waits for the first"

        answerer.gate.set()
        assert (await _settled(registry, first.id)).state is JobState.done
        assert (await _settled(registry, second.id)).state is JobState.done
        tasks.cancel_scope.cancel()

    assert answerer.most == 1


class _LaneLedger(FileLedger):
    """The file journal answering `claim_next` by lane, as the Postgres ledger does."""

    supports_leases = True
    node = "test-node"

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.asked: list[bool | None] = []

    async def claim_next(self, lease_seconds: float, *, turns: bool | None = None) -> Job | None:
        self.asked.append(turns)
        return None


@pytest.mark.parametrize(("with_chat", "lanes"), [(True, {False, True}), (False, {False})])
async def test_a_node_claims_only_the_lanes_it_can_run(
    tmp_path: Path, with_chat: bool, lanes: set[bool]
) -> None:
    # A worker without a chat service cannot write an answer: claiming a turn there would
    # fail it. The turn stays queued for a node that can.
    ledger = _LaneLedger(tmp_path / "jobs")
    async with anyio.create_task_group() as tasks:
        pipeline = await _pipeline(tmp_path, FakeAnswerer())
        chat = ChatService.attach(pipeline, tmp_path / "sessions") if with_chat else None
        registry = await JobRegistry.open(pipeline, tasks, ledger=ledger, consume=False, chat=chat)
        tasks.start_soon(claim_loop, registry)
        await anyio.wait_all_tasks_blocked()
        tasks.cancel_scope.cancel()

    assert set(ledger.asked) == lanes
