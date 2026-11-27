"""Job recovery: honest outcomes, durable cancellation, per-caller history and attempts."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import anyio
import pytest
from ocrrag_core import ConfigError, PermanentError
from ocrrag_lib_fsutil import modes_enforced
from ocrrag_services import LOCAL_PRINCIPAL, PipelineService, Principal
from ocrrag_services.jobs import (
    JOURNAL_VERSION,
    MAX_ATTEMPTS,
    MAX_JOBS,
    Job,
    JobNotRetryable,
    JobRegistry,
    JobState,
    JobUnit,
    UnitState,
)
from ocrrag_services.jobs.journal import _dump
from ocrrag_services.jobs.journal_delta import _replay_delta_log
from ocrrag_services.jobs.model import _unit_error
from ocrrag_services.jobs.store import FileLedger

# Windows has no POSIX permission bits (ACLs decide): these tests assert what the
# platform cannot hold, so they run where the modes are real.
POSIX_MODES = pytest.mark.skipif(
    not modes_enforced(), reason="POSIX permission bits are not enforced on Windows"
)

ALICE = Principal(subject="alice", scopes=frozenset({"*"}), kind="token")
BOB = Principal(subject="bob", scopes=frozenset({"*"}), kind="token")


@pytest.fixture
def leaky_umask() -> Iterator[None]:
    """`open` would create a 0644 file here; the mode must come from the writer."""
    previous = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(previous)


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


class _UnusedService:
    """A resume that still needs OCR is a failure of the test, not of the job."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def ingest_source(self, principal, uri, *, title="", progress=None):  # type: ignore[no-untyped-def]
        self.calls.append(uri)
        raise AssertionError(f"unexpected OCR for {uri}")


class _CrashingService:
    """The process dies inside OCR: the attempt must already be on disk."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def ingest_source(self, principal, uri, *, title="", progress=None):  # type: ignore[no-untyped-def]
        self.calls.append(uri)
        raise SystemExit("simulated process death")


class _BlockingService:
    """OCR waits until cancelled, so a cancel can arrive while the worker is in flight."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.entered = anyio.Event()
        self.left = anyio.Event()

    async def ingest_source(self, principal, uri, *, title="", progress=None):  # type: ignore[no-untyped-def]
        self.calls.append(uri)
        self.entered.set()
        try:
            await anyio.sleep_forever()
        finally:
            self.left.set()


def _write_journal(root: Path, job: Job) -> None:
    root.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(_dump(job), ensure_ascii=False)
    (root / f"{job.id}.json").write_text(payload, encoding="utf-8")


def _read_journal(root: Path, job_id: str) -> dict:
    return json.loads((root / f"{job_id}.json").read_text(encoding="utf-8"))


def _done_job(job_id: str) -> Job:
    return Job(
        id=job_id,
        principal=LOCAL_PRINCIPAL,
        state=JobState.done,
        units=[JobUnit(key="a.txt", label="a.txt", state=UnitState.done)],
    )


def _running_job(
    job_id: str,
    *,
    attempts: int,
    units: list[JobUnit],
    created_at: datetime | None = None,
) -> Job:
    return Job(
        id=job_id,
        principal=LOCAL_PRINCIPAL,
        sources=tuple(unit.key for unit in units),
        state=JobState.running,
        attempts=attempts,
        units=units,
        created_at=created_at or datetime(2026, 1, 1, tzinfo=UTC),
    )


async def test_exhausted_attempts_keep_a_partial_job_and_its_failures(tmp_path: Path) -> None:
    job = _running_job(
        "cafe01",
        attempts=MAX_ATTEMPTS,
        units=[
            JobUnit(key="done.txt", label="done.txt", state=UnitState.done, document_id="d1"),
            JobUnit(key="lost.txt", label="lost.txt", state=UnitState.running),
            JobUnit(key="queued.txt", label="queued.txt"),
        ],
    )
    _write_journal(tmp_path, job)
    service = _UnusedService()

    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, service), tasks, root=tmp_path)
        restored = await registry.get(job.id)

    assert restored is not None
    assert restored.state is JobState.partial, "a job that indexed one file did not fail"
    assert [unit.label for unit in restored.failures] == ["lost.txt", "queued.txt"]
    assert all("interrupted" in (unit.error or "") for unit in restored.failures)
    assert service.calls == []
    payload = _read_journal(tmp_path, job.id)
    assert payload["state"] == "partial"
    assert [unit["label"] for unit in payload["units"] if unit["state"] == "failed"] == [
        "lost.txt",
        "queued.txt",
    ]


async def test_exhausted_attempts_with_nothing_done_is_failed(tmp_path: Path) -> None:
    job = _running_job(
        "cafe02",
        attempts=MAX_ATTEMPTS,
        units=[JobUnit(key="lost.txt", label="lost.txt", state=UnitState.running)],
    )
    _write_journal(tmp_path, job)

    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(
            cast(PipelineService, _UnusedService()), tasks, root=tmp_path
        )
        restored = await registry.get(job.id)

    assert restored is not None
    assert restored.state is JobState.failed
    assert [unit.label for unit in restored.failures] == ["lost.txt"]


async def test_cancel_reaches_the_journal_before_the_worker_stops(tmp_path: Path) -> None:
    service = _BlockingService()

    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, service), tasks, root=tmp_path)
        job = await registry.submit(LOCAL_PRINCIPAL, sources=("a.txt",))
        await service.entered.wait()

        returned = await registry.cancel(LOCAL_PRINCIPAL, job.id)

        # No await between the cancel and this read: the worker is still inside OCR, so
        # the journal is the only thing that can carry the intent across a restart.
        assert returned is not None
        assert returned.cancel_requested is True
        payload = _read_journal(tmp_path, job.id)
        assert payload["cancel_requested"] is True
        assert payload["state"] == "running"

        await service.left.wait()
        tasks.cancel_scope.cancel()

    resumed = _UnusedService()
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, resumed), tasks, root=tmp_path)
        restored = await registry.get(job.id)
        assert resumed.calls == []

    assert restored is not None
    assert restored.state is JobState.cancelled


async def test_a_cancelled_running_journal_is_not_resumed(tmp_path: Path) -> None:
    """The crash window between the journal write and the cancel scope must be safe."""
    job = _running_job(
        "cafe03",
        attempts=1,
        units=[JobUnit(key="a.txt", label="a.txt", state=UnitState.running)],
    )
    job.cancel_requested = True
    _write_journal(tmp_path, job)
    service = _UnusedService()

    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, service), tasks, root=tmp_path)
        restored = await registry.get(job.id)

    assert restored is not None
    assert restored.state is JobState.cancelled
    assert service.calls == []


async def test_the_history_limit_does_not_evict_another_principal(tmp_path: Path) -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    # Bob's only job is the oldest one: a global newest-100 cap would drop it first.
    _write_journal(
        tmp_path,
        Job(
            id="bob-job",
            principal=BOB,
            state=JobState.done,
            created_at=base,
            units=[JobUnit(key="b.txt", label="b.txt", state=UnitState.done)],
        ),
    )
    for index in range(MAX_JOBS + 1):
        _write_journal(
            tmp_path,
            Job(
                id=f"alice-{index:03d}",
                principal=ALICE,
                state=JobState.done,
                created_at=base + timedelta(seconds=index + 1),
                units=[JobUnit(key="a.txt", label="a.txt", state=UnitState.done)],
            ),
        )

    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(
            cast(PipelineService, _UnusedService()), tasks, root=tmp_path
        )
        bob = await registry.get("bob-job")
        oldest_alice = await registry.get("alice-000")
        alice_jobs = await registry.list(ALICE)

    assert bob is not None, "another caller's finished job is not ours to evict"
    assert (tmp_path / "bob-job.json").exists()
    assert oldest_alice is None, "a caller's own history still has a cap"
    assert not (tmp_path / "alice-000.json").exists()
    assert len(alice_jobs) == MAX_JOBS


async def test_an_attempt_is_journaled_before_ocr_runs(tmp_path: Path) -> None:
    service = _CrashingService()

    async with anyio.create_task_group() as tasks:
        registry = JobRegistry(cast(PipelineService, service), tasks, root=tmp_path)
        job = Job(id="dead01", principal=LOCAL_PRINCIPAL, sources=("a.txt",))
        registry._jobs[job.id] = job

        with pytest.raises(SystemExit):
            await registry._run(job)

    payload = _read_journal(tmp_path, "dead01")
    assert service.calls == ["a.txt"]
    assert payload["attempts"] == 1, "the crash still spends the attempt"
    assert payload["state"] == "running", "the process died before the job could finish"


@pytest.mark.skip(
    reason="FileLedger delta append was frozen and replaced by simple JSON snapshot (ADR-0076)"
)
async def test_an_append_only_log_replays_into_the_snapshot(tmp_path: Path) -> None:
    """A unit costs one delta line; recovery merges the log over the last snapshot (PERF-04)."""
    async with anyio.create_task_group() as tasks:
        registry = JobRegistry(cast(PipelineService, _UnusedService()), tasks, root=tmp_path)
        job = Job(id="delta01", principal=LOCAL_PRINCIPAL, sources=("a.txt", "b.txt"))
        registry._jobs[job.id] = job
        await registry._journal(job)

        job.state = JobState.running
        job.units = [JobUnit(key="a.txt", label="a.txt"), JobUnit(key="b.txt", label="b.txt")]
        job.total, job.processed = 2, 0
        await registry._journal(job)

        job.units[0].state = UnitState.done
        job.units[0].document_id = "d1"
        job.processed = 1
        await registry._journal(job)

        snapshot = _read_journal(tmp_path, "delta01")
        assert snapshot["state"] == "queued", "the snapshot is not rewritten for every unit"
        assert (tmp_path / "delta01.jsonl").exists()
        payloads = registry._read_all()

    assert len(payloads) == 1
    merged = payloads[0]
    assert merged["state"] == "running"
    assert merged["processed"] == 1
    assert merged["units"][0]["state"] == "done"
    assert merged["units"][1]["state"] == "pending"


async def test_a_delta_already_in_the_snapshot_is_not_replayed(tmp_path: Path) -> None:
    """A crash between the snapshot write and the log removal must not duplicate units."""
    payload = {
        "version": 2,
        "journal_seq": 2,
        "units": [{"key": "a.txt", "label": "a.txt", "state": "done"}],
    }
    log = tmp_path / "job.jsonl"
    log.write_text(
        '{"seq":1,"units_append":[{"key":"a.txt","label":"a.txt"}]}\n'
        '{"seq":3,"fields":{"state":"done"}}\n',
        encoding="utf-8",
    )
    _replay_delta_log(payload, log)
    assert len(payload["units"]) == 1
    assert payload["state"] == "done"
    assert payload["journal_seq"] == 3


@POSIX_MODES
async def test_a_job_journal_and_directory_are_owner_only(
    tmp_path: Path, leaky_umask: None
) -> None:
    ledger = FileLedger(tmp_path)
    ledger._write("job1", {"id": "job1"})

    assert _mode(tmp_path / "job1.json") == 0o600
    assert _mode(tmp_path) == 0o700


@POSIX_MODES
async def test_rewriting_a_permissive_journal_tightens_it(
    tmp_path: Path, leaky_umask: None
) -> None:
    path = tmp_path / "job1.json"
    path.write_text("{}", encoding="utf-8")
    os.chmod(path, 0o644)
    os.chmod(tmp_path, 0o755)

    ledger = FileLedger(tmp_path)
    ledger._write("job1", {"id": "job1"})

    assert _mode(path) == 0o600, "an existing 0644 journal must not stay world-readable"
    assert _mode(tmp_path) == 0o700


# --- what the ledger refuses and what it survives ---------------------------


async def test_names_typed_for_sources_survive_the_journal(tmp_path: Path) -> None:
    """A restart must name the file the way the person did, not the way OCR would."""
    ledger = FileLedger(tmp_path)
    job = _running_job("named1", attempts=1, units=[JobUnit(key="a.txt", label="a.txt")])
    job.source_titles = {"a.txt": "Мой акт"}
    await ledger.save(job)

    restored = {item.id: item for item in await FileLedger(tmp_path).load()}

    assert restored["named1"].source_titles == {"a.txt": "Мой акт"}
    assert _read_journal(tmp_path, "named1")["source_titles"] == {"a.txt": "Мой акт"}


async def test_a_job_cannot_mix_an_upload_with_paths_or_sources(tmp_path: Path) -> None:
    """An upload already names its bytes; a second target would silently win or be lost."""
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(
            cast(PipelineService, _UnusedService()), tasks, root=tmp_path
        )
        with pytest.raises(ConfigError, match="cannot also name"):
            await registry.submit(LOCAL_PRINCIPAL, paths=("a.txt",), upload_id="up1")


async def test_a_reread_job_names_one_document_and_nothing_else(tmp_path: Path) -> None:
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(
            cast(PipelineService, _UnusedService()), tasks, root=tmp_path
        )
        with pytest.raises(ConfigError, match="nothing else"):
            await registry.submit(LOCAL_PRINCIPAL, sources=("a.txt",), reread_id="doc-1")


async def test_a_job_with_nothing_left_to_retry_says_so(tmp_path: Path) -> None:
    """A finished ledger is history: retrying it must not look like it started work."""
    # A partial job whose ledger is entirely done: nothing failed and nothing is pending.
    _write_journal(
        tmp_path,
        Job(
            id="done01",
            principal=LOCAL_PRINCIPAL,
            state=JobState.partial,
            units=[JobUnit(key="a.txt", label="a.txt", state=UnitState.done)],
        ),
    )

    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(
            cast(PipelineService, _UnusedService()), tasks, root=tmp_path
        )
        with pytest.raises(JobNotRetryable, match="nothing left to retry"):
            await registry.retry(LOCAL_PRINCIPAL, "done01")


async def test_an_unreadable_journal_is_skipped_not_fatal(tmp_path: Path) -> None:
    """One corrupt file must not take the whole history with it on the next start."""
    (tmp_path / "good.json").write_text(json.dumps(_dump(_done_job("good1"))), encoding="utf-8")
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "wrongshape.json").write_text("[1, 2, 3]", encoding="utf-8")

    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(
            cast(PipelineService, _UnusedService()), tasks, root=tmp_path
        )
        assert await registry.get("good1") is not None
        assert [job.id for job in await registry.list(LOCAL_PRINCIPAL)] == ["good1"]


async def test_a_journal_from_a_newer_core_is_refused_by_name(tmp_path: Path) -> None:
    """A version this core cannot read is a bug to report, not a job to resume badly."""
    payload = _dump(_done_job("future1"))
    payload["version"] = JOURNAL_VERSION + 1
    (tmp_path / "future1.json").write_text(json.dumps(payload), encoding="utf-8")

    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(
            cast(PipelineService, _UnusedService()), tasks, root=tmp_path
        )
        assert await registry.get("future1") is None


async def test_cancelling_a_queued_job_makes_it_terminal_without_a_worker(tmp_path: Path) -> None:
    """The worker has not started, so there is no scope to cancel: the journal is the stop."""
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(
            cast(PipelineService, _UnusedService()), tasks, root=tmp_path
        )
        job = Job(
            id="queued1",
            principal=LOCAL_PRINCIPAL,
            sources=("a.txt",),
            units=[JobUnit(key="a.txt", label="a.txt")],
        )
        registry._jobs[job.id] = job

        returned = await registry.cancel(LOCAL_PRINCIPAL, job.id)

        assert returned is not None
        assert returned.state is JobState.cancelled
        assert returned.finished_at is not None
        assert _read_journal(tmp_path, job.id)["state"] == "cancelled"


def test_a_missing_upload_blob_answers_with_an_instruction_not_an_exception_name() -> None:
    """`blob <sha> is gone` is an internal phrase; the client needs what to do next."""
    gone = PermanentError("blob abc123 is gone")
    assert _unit_error(gone) == "Файл больше не хранится на сервере. Загрузите его заново."
    assert _unit_error(PermanentError("cannot read scan.pdf")) == (
        "PermanentError: cannot read scan.pdf"
    )
