"""Batch jobs persist their intent and report each document independently."""

from typing import cast

import anyio
import pytest
from ocrrag_core import ConfigError
from ocrrag_services import LOCAL_PRINCIPAL, PipelineService, Principal
from ocrrag_services.jobs import Job, JobRegistry, JobState
from ocrrag_services.jobs.journal import _dump, _load
from ocrrag_services.jobs.model import JobKind, _outcome
from ocrrag_services.principal import Forbidden


class BatchService:
    def __init__(self) -> None:
        self.changed = []

    async def update_document_meta(self, principal, document_id, *, attrs):
        if document_id == "bad":
            raise OSError("private storage detail")
        self.changed.append((document_id, dict(attrs)))


def test_batch_intent_survives_journal_roundtrip():
    job = Job(
        id="abc",
        principal=LOCAL_PRINCIPAL,
        batch_action="tag",
        batch_ids=("one", "two"),
        batch_labels=("Документ 1", "Документ 2"),
        batch_attrs={"year": "2026"},
    )
    restored = _load(_dump(job))
    assert restored.kind == JobKind.batch
    assert restored.targets == ("Документ 1", "Документ 2")
    assert restored.batch_attrs == {"year": "2026"}


async def test_batch_worker_continues_after_one_failure():
    service = BatchService()
    async with anyio.create_task_group() as tasks:
        registry = JobRegistry(cast(PipelineService, service), tasks, root=None)
        job = Job(
            id="abc",
            principal=LOCAL_PRINCIPAL,
            batch_action="tag",
            batch_ids=("one", "two", "bad", "three"),
            batch_attrs={"year": "2026"},
        )
        await registry._ingest(job)
        assert _outcome(job) == JobState.partial
        assert (job.processed, job.total) == (4, 4)
        assert [u.key for u in job.failures] == ["bad"]
        assert job.failures[0].error == "internal error: OSError"
        assert service.changed == [
            ("one", {"year": "2026"}),
            ("two", {"year": "2026"}),
            ("three", {"year": "2026"}),
        ]


async def test_batch_rejects_invalid_input_and_unauthorized_caller():
    async with anyio.create_task_group() as tasks:
        registry = JobRegistry(cast(PipelineService, BatchService()), tasks, root=None)
        with pytest.raises(Forbidden):
            await registry.submit(
                Principal(subject="reader"), batch_action="delete", batch_ids=["a"]
            )
        with pytest.raises(ConfigError):
            await registry.submit(LOCAL_PRINCIPAL, batch_action="delete", batch_ids=["a", "a"])
        with pytest.raises(ConfigError):
            await registry.submit(
                LOCAL_PRINCIPAL, batch_action="tag", batch_ids=["a"], batch_attrs={"x": ""}
            )


async def test_retry_preserves_batch_intent_and_only_retries_failed_units():
    service = BatchService()
    async with anyio.create_task_group() as tasks:
        registry = JobRegistry(cast(PipelineService, service), tasks, root=None)
        original = await registry.submit(
            LOCAL_PRINCIPAL,
            batch_action="tag",
            batch_ids=["one", "bad", "three"],
            batch_attrs={"year": "2026"},
        )
        while original.state not in (JobState.partial, JobState.failed, JobState.done):  # noqa: ASYNC110
            await anyio.sleep(0.001)
        retry = await registry.retry(LOCAL_PRINCIPAL, original.id)
        assert retry is not None
        while retry.state not in (JobState.partial, JobState.failed, JobState.done):  # noqa: ASYNC110
            await anyio.sleep(0.001)
        assert retry.batch_action == "tag"
        assert retry.batch_attrs == {"year": "2026"}
        assert [unit.key for unit in retry.units] == ["bad"]
        assert service.changed == [("one", {"year": "2026"}), ("three", {"year": "2026"})]


def test_upload_batch_roundtrip_keeps_duplicate_blobs_as_separate_units():
    job = Job(
        id="abc",
        principal=LOCAL_PRINCIPAL,
        upload_items=(("same", "first.pdf", "First"), ("same", "second.pdf", "Second")),
    )
    restored = _load(_dump(job))
    assert restored.kind == JobKind.upload
    assert restored.targets == ("first.pdf", "second.pdf")
    assert restored.upload_items == job.upload_items


async def test_interrupted_delete_reports_ambiguous_missing_document():
    from ocrrag_services.jobs.batch import apply_unit
    from ocrrag_services.jobs.model import JobUnit, UnitState
    from ocrrag_services.views import DocumentNotFound

    class AlreadyDeleted:
        async def delete_document(self, principal, document_id):
            raise DocumentNotFound(document_id)

    job = Job(id="abc", principal=LOCAL_PRINCIPAL, batch_action="delete", batch_ids=("one",))
    unit = JobUnit(key="one", label="one", attempts=2)
    await apply_unit(cast(PipelineService, AlreadyDeleted()), job, unit)
    assert unit.state == UnitState.failed
    assert "previous delete may have completed" in (unit.error or "")


async def test_cancel_waits_for_current_batch_item_and_stops_before_the_next():
    class BlockingBatch:
        def __init__(self) -> None:
            self.entered = anyio.Event()
            self.release = anyio.Event()
            self.changed: list[str] = []

        async def update_document_meta(self, principal, document_id, *, attrs):
            self.entered.set()
            await self.release.wait()
            self.changed.append(document_id)

    service = BlockingBatch()
    async with anyio.create_task_group() as tasks:
        registry = JobRegistry(cast(PipelineService, service), tasks, root=None)
        job = await registry.submit(
            LOCAL_PRINCIPAL,
            batch_action="tag",
            batch_ids=["one", "two"],
            batch_attrs={"year": "2026"},
        )
        with anyio.fail_after(2):
            await service.entered.wait()
            await registry.cancel(LOCAL_PRINCIPAL, job.id)
            service.release.set()
            while job.state != JobState.cancelled:  # noqa: ASYNC110
                await anyio.sleep(0.001)
        assert service.changed == ["one"]
        assert job.processed == 1
        assert job.units[0].state.value == "done"
