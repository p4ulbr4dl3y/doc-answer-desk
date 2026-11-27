"""The job stream: a zero poll must not spin, and an idle connection must stay alive."""

from __future__ import annotations

from typing import cast

import anyio
import pytest
from litestar.response import ServerSentEventMessage
from ocrrag_api.routes import jobs as jobs_routes
from ocrrag_api.routes.jobs import JOB_STREAM_MIN_POLL_S, _stream_jobs
from ocrrag_services import LOCAL_PRINCIPAL
from ocrrag_services.jobs import Job, JobRegistry, JobState


class _CountingRegistry:
    """The slice of `JobRegistry` the stream uses, with a call counter for the busy loop."""

    def __init__(self) -> None:
        self.calls = 0

    async def list(self, principal):  # type: ignore[no-untyped-def]
        self.calls += 1
        return ()


class _OneJobRegistry:
    def __init__(self, job: Job) -> None:
        self._job = job

    async def list(self, principal):  # type: ignore[no-untyped-def]
        return (self._job,)


async def test_zero_poll_does_not_spin_the_event_loop() -> None:
    registry = _CountingRegistry()
    stream = _stream_jobs(cast(JobRegistry, registry), LOCAL_PRINCIPAL, 0)
    snapshot = await anext(stream)
    assert snapshot["event"] == "snapshot"

    # No job changes, so the only thing that can happen is a poll. At the 0.25 s floor
    # this window holds three polls; `sleep(0)` would hold thousands.
    with anyio.move_on_after(0.6):
        async for _ in stream:
            pass
    await stream.aclose()

    assert registry.calls >= 2
    assert registry.calls <= 5


async def test_an_idle_stream_sends_a_keep_alive_comment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(jobs_routes, "JOB_STREAM_KEEP_ALIVE_S", 0.01)
    registry = _CountingRegistry()
    stream = _stream_jobs(cast(JobRegistry, registry), LOCAL_PRINCIPAL, 0)
    snapshot = await anext(stream)
    assert snapshot["event"] == "snapshot"

    keep_alive = await anext(stream)

    assert isinstance(keep_alive, ServerSentEventMessage)
    assert keep_alive.comment == "keep-alive"
    assert keep_alive.data is None
    await stream.aclose()


async def test_a_change_still_arrives_at_the_poll_floor() -> None:
    job = Job(id="j1", principal=LOCAL_PRINCIPAL, state=JobState.running, stage="ocr")
    registry = _OneJobRegistry(job)
    stream = _stream_jobs(cast(JobRegistry, registry), LOCAL_PRINCIPAL, 0)
    snapshot = await anext(stream)
    assert snapshot["event"] == "snapshot"

    job.stage = "chunking"
    change = await anext(stream)

    assert change["event"] == "stage"
    assert JOB_STREAM_MIN_POLL_S > 0
    await stream.aclose()
