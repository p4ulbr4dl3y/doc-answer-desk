"""One file of a job: taken back, renamed, read again (ADR-0092)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import anyio
import pytest
from ocrrag_core import ConfigError, PermanentError
from ocrrag_services import LOCAL_PRINCIPAL, IngestReport, PipelineService, Principal
from ocrrag_services.jobs import (
    JOURNAL_VERSION,
    Job,
    JobNotRetryable,
    JobRegistry,
    JobState,
    JobUnit,
    JobUnitConflict,
    JobUnitNotFound,
    UnitState,
    unit_views,
)
from ocrrag_services.jobs.journal import _dump, _load

BOB = Principal(subject="bob", scopes=frozenset({"*"}), kind="token")


class _Desk:
    """OCR that waits for the test: a file is read only when its gate opens."""

    def __init__(self, *, broken: tuple[str, ...] = ()) -> None:
        self.broken = broken
        self.started: list[str] = []
        self.titles: dict[str, str] = {}
        self.aborted: list[str] = []
        self.entered = {name: anyio.Event() for name in "abcd"}
        self.gates = {name: anyio.Event() for name in "abcd"}

    def open_all(self) -> None:
        for gate in self.gates.values():
            gate.set()

    async def ingest_source(self, principal, uri, *, title="", progress=None):  # type: ignore[no-untyped-def]
        self.started.append(uri)
        self.titles[uri] = title
        self.entered[uri].set()
        try:
            await self.gates[uri].wait()
        except anyio.get_cancelled_exc_class():
            self.aborted.append(uri)
            raise
        if uri in self.broken:
            raise PermanentError(f"cannot read {uri}")
        return IngestReport(
            namespace="default", document_id=f"doc-{uri}", source=uri, pages=1, chunks=1
        )


async def _settled(registry: JobRegistry, job_id: str) -> Job:
    with anyio.fail_after(5):
        while True:
            job = await registry.get(job_id)
            assert job is not None
            if job.state not in (JobState.queued, JobState.running):
                return job
            await anyio.sleep(0.01)


def _states(job: Job) -> list[str]:
    return [unit.state.value for unit in unit_views(job)]


async def test_a_queued_job_already_lists_its_files(tmp_path: Path) -> None:
    desk = _Desk()
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, desk), tasks, root=tmp_path)
        first = await registry.submit(LOCAL_PRINCIPAL, sources=("a",))
        second = await registry.submit(
            LOCAL_PRINCIPAL, sources=("b", "c"), source_titles={"c": "Договор"}
        )

        assert second.state is JobState.queued
        assert [(unit.label, unit.title) for unit in unit_views(second)] == [
            ("b", ""),
            ("c", "Договор"),
        ]
        assert second.total == 2
        desk.open_all()
        await _settled(registry, first.id)
        await _settled(registry, second.id)
        tasks.cancel_scope.cancel()


async def test_a_waiting_file_taken_back_is_never_read(tmp_path: Path) -> None:
    desk = _Desk()
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, desk), tasks, root=tmp_path)
        job = await registry.submit(LOCAL_PRINCIPAL, sources=("a", "b", "c"))
        await desk.entered["a"].wait()

        answered = await registry.skip_unit(LOCAL_PRINCIPAL, job.id, 1)

        assert answered is not None
        assert _states(answered) == ["running", "skipped", "pending"]
        assert answered.total == 2
        journal = json.loads((tmp_path / f"{job.id}.json").read_text(encoding="utf-8"))
        assert journal["units"][1]["state"] == "skipped", "the request is durable at once"
        # Asking again is the same answer, not a conflict.
        assert await registry.skip_unit(LOCAL_PRINCIPAL, job.id, 1) is answered

        desk.open_all()
        done = await _settled(registry, job.id)
        tasks.cancel_scope.cancel()

    assert desk.started == ["a", "c"]
    assert done.state is JobState.done, "a file taken back is not a failure"
    assert (done.total, done.processed) == (2, 2)
    assert [report.document_id for report in done.documents] == ["doc-a", "doc-c"]


async def test_the_file_being_read_is_aborted_and_the_job_goes_on(tmp_path: Path) -> None:
    desk = _Desk()
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, desk), tasks, root=tmp_path)
        job = await registry.submit(LOCAL_PRINCIPAL, sources=("a", "b"))
        await desk.entered["a"].wait()

        answered = await registry.skip_unit(LOCAL_PRINCIPAL, job.id, 0)
        assert answered is not None
        assert _states(answered) == ["skipped", "pending"]

        await desk.entered["b"].wait()
        desk.gates["b"].set()
        done = await _settled(registry, job.id)
        tasks.cancel_scope.cancel()

    assert desk.aborted == ["a"], "the OCR request in flight was interrupted"
    assert _states(done) == ["skipped", "done"]
    assert done.state is JobState.done
    assert done.cancel_requested is False


async def test_taking_back_every_file_of_a_queued_job_cancels_it(tmp_path: Path) -> None:
    desk = _Desk()
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, desk), tasks, root=tmp_path)
        busy = await registry.submit(LOCAL_PRINCIPAL, sources=("a",))
        job = await registry.submit(LOCAL_PRINCIPAL, sources=("b", "c"))
        await desk.entered["a"].wait()

        await registry.skip_unit(LOCAL_PRINCIPAL, job.id, 0)
        answered = await registry.skip_unit(LOCAL_PRINCIPAL, job.id, 1)

        assert answered is not None
        assert answered.state is JobState.cancelled
        desk.open_all()
        await _settled(registry, busy.id)
        tasks.cancel_scope.cancel()

    assert desk.started == ["a"]


async def test_taking_back_the_last_file_of_a_running_job_ends_it_as_cancelled(
    tmp_path: Path,
) -> None:
    desk = _Desk()
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, desk), tasks, root=tmp_path)
        job = await registry.submit(LOCAL_PRINCIPAL, sources=("a",))
        await desk.entered["a"].wait()
        await registry.skip_unit(LOCAL_PRINCIPAL, job.id, 0)
        done = await _settled(registry, job.id)
        tasks.cancel_scope.cancel()

    assert done.state is JobState.cancelled


async def test_a_read_or_failed_file_and_a_finished_job_refuse(tmp_path: Path) -> None:
    desk = _Desk(broken=("b",))
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, desk), tasks, root=tmp_path)
        job = await registry.submit(LOCAL_PRINCIPAL, sources=("a", "b", "c"))
        desk.gates["a"].set()
        desk.gates["b"].set()
        await desk.entered["c"].wait()

        with pytest.raises(JobUnitConflict, match="already done"):
            await registry.skip_unit(LOCAL_PRINCIPAL, job.id, 0)
        with pytest.raises(JobUnitConflict, match="already failed"):
            await registry.skip_unit(LOCAL_PRINCIPAL, job.id, 1)
        with pytest.raises(JobUnitNotFound):
            await registry.skip_unit(LOCAL_PRINCIPAL, job.id, 3)
        assert await registry.skip_unit(BOB, job.id, 2) is None, "not this caller's job"

        desk.gates["c"].set()
        done = await _settled(registry, job.id)
        with pytest.raises(JobUnitConflict, match="already finished"):
            await registry.skip_unit(LOCAL_PRINCIPAL, job.id, 2)
        tasks.cancel_scope.cancel()

    assert done.state is JobState.partial


async def test_a_waiting_file_is_renamed_and_read_under_the_new_name(tmp_path: Path) -> None:
    desk = _Desk()
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, desk), tasks, root=tmp_path)
        job = await registry.submit(
            LOCAL_PRINCIPAL, sources=("a", "b", "c"), source_titles={"c": "Старое имя"}
        )
        await desk.entered["a"].wait()

        answered = await registry.rename_unit(LOCAL_PRINCIPAL, job.id, 1, "  Акт сверки  ")
        assert answered is not None
        assert unit_views(answered)[1].title == "Акт сверки"
        # An empty name is a decision too: the file name after all.
        await registry.rename_unit(LOCAL_PRINCIPAL, job.id, 2, " ")

        with pytest.raises(JobUnitConflict, match="no longer waiting"):
            await registry.rename_unit(LOCAL_PRINCIPAL, job.id, 0, "Поздно")
        with pytest.raises(ConfigError, match="visible line"):
            await registry.rename_unit(LOCAL_PRINCIPAL, job.id, 1, "x" * 5000)

        desk.open_all()
        await _settled(registry, job.id)
        tasks.cancel_scope.cancel()

    assert desk.titles == {"a": "", "b": "Акт сверки", "c": ""}


async def test_an_upload_batch_file_is_renamed_by_its_place(tmp_path: Path) -> None:
    job = Job(
        id="cafe01",
        principal=LOCAL_PRINCIPAL,
        upload_items=(("u1", "a.pdf", ""), ("u2", "b.pdf", "Был")),
        title_requested={"1": "Стал"},
        units=[JobUnit(key="0", label="a.pdf"), JobUnit(key="1", label="b.pdf")],
    )
    assert [unit.title for unit in unit_views(job)] == ["", "Стал"]


async def test_a_job_of_paths_has_no_names_to_set(tmp_path: Path) -> None:
    desk = _Desk()
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, desk), tasks, root=tmp_path)
        busy = await registry.submit(LOCAL_PRINCIPAL, sources=("a",))
        await desk.entered["a"].wait()
        job = await registry.submit(LOCAL_PRINCIPAL, reread_id="doc-1", reread_label="doc")
        with pytest.raises(JobUnitConflict, match="not named by hand"):
            await registry.rename_unit(LOCAL_PRINCIPAL, job.id, 0, "Имя")
        await registry.cancel(LOCAL_PRINCIPAL, job.id)
        desk.open_all()
        await _settled(registry, busy.id)
        tasks.cancel_scope.cancel()


async def test_a_cancelled_job_is_retried_with_its_names_and_without_what_was_taken_back(
    tmp_path: Path,
) -> None:
    desk = _Desk()
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, desk), tasks, root=tmp_path)
        job = await registry.submit(
            LOCAL_PRINCIPAL, sources=("a", "b", "c", "d"), source_titles={"c": "Договор"}
        )
        desk.gates["a"].set()
        await desk.entered["b"].wait()
        await registry.skip_unit(LOCAL_PRINCIPAL, job.id, 3)
        await registry.rename_unit(LOCAL_PRINCIPAL, job.id, 2, "Договор аренды")
        await registry.cancel(LOCAL_PRINCIPAL, job.id)
        parent = await _settled(registry, job.id)

        assert parent.state is JobState.cancelled
        assert _states(parent) == ["done", "pending", "pending", "skipped"], (
            "the file in flight was not read: it is work left, not a failure"
        )

        child = await registry.retry(LOCAL_PRINCIPAL, job.id)
        assert child is not None
        assert child.retry_of == job.id
        desk.open_all()
        done = await _settled(registry, child.id)
        tasks.cancel_scope.cancel()

    assert [unit.label for unit in done.units] == ["b", "c"]
    assert desk.started == ["a", "b", "b", "c"], "the read file is not paid for twice"
    assert desk.titles["c"] == "Договор аренды"
    assert done.state is JobState.done


async def test_one_failed_file_is_retried_alone(tmp_path: Path) -> None:
    desk = _Desk(broken=("a", "c"))
    desk.open_all()
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, desk), tasks, root=tmp_path)
        job = await registry.submit(LOCAL_PRINCIPAL, sources=("a", "b", "c"))
        parent = await _settled(registry, job.id)
        assert _states(parent) == ["failed", "done", "failed"]

        with pytest.raises(JobNotRetryable, match="nothing left"):
            await registry.retry(LOCAL_PRINCIPAL, job.id, unit=1)
        with pytest.raises(JobUnitNotFound):
            await registry.retry(LOCAL_PRINCIPAL, job.id, unit=9)

        desk.broken = ()
        child = await registry.retry(LOCAL_PRINCIPAL, job.id, unit=2)
        assert child is not None
        done = await _settled(registry, child.id)
        tasks.cancel_scope.cancel()

    assert [unit.label for unit in done.units] == ["c"]
    assert done.state is JobState.done


async def test_requests_survive_the_journal_and_a_restart(tmp_path: Path) -> None:
    job = Job(
        id="cafe02",
        principal=LOCAL_PRINCIPAL,
        sources=("a", "b", "c"),
        state=JobState.running,
        attempts=1,
        skip_requested=["a"],
        title_requested={"b": "Имя"},
        units=[
            JobUnit(key="a", label="a", state=UnitState.skipped),
            JobUnit(key="b", label="b", state=UnitState.running, attempts=1),
            JobUnit(key="c", label="c"),
        ],
    )
    payload = _dump(job)
    assert payload["version"] == JOURNAL_VERSION == 5
    assert _load(json.loads(json.dumps(payload))) == job
    (tmp_path / "cafe02.json").write_text(json.dumps(payload), encoding="utf-8")

    desk = _Desk()
    desk.open_all()
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, desk), tasks, root=tmp_path)
        done = await _settled(registry, "cafe02")
        tasks.cancel_scope.cancel()

    assert desk.started == ["b", "c"], "a restart does not bring a taken-back file back"
    assert desk.titles["b"] == "Имя"
    assert done.state is JobState.done


def test_a_version_3_journal_is_still_read() -> None:
    job = Job(id="cafe03", principal=LOCAL_PRINCIPAL, sources=("a",))
    payload = _dump(job)
    payload["version"] = 3
    del payload["skip_requested"], payload["title_requested"]
    restored = _load(payload)
    assert (restored.skip_requested, restored.title_requested) == ([], {})
