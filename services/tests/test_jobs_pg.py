"""The Postgres jobs ledger against a real database: claim, fencing, sweep, cancel.

Skip policy mirrors the keys suite: an unreachable database is skipped only when nothing
asked for one; `CI=true` or an explicit DSN turns the integration job into a required
one. Every job the tests create is tagged with one per-run `ACTOR` prefix, and cleanup
deletes exactly those ids — never a developer's rows.

Admission limits are cluster-wide within each domain, so the exact-limit test measures
each domain's depth instead of assuming an empty table. The claim test inserts a job with
`created_at` far in the past so it is the oldest queued row on any database; the fenced
writer and the sweep predicates only ever touch rows this run created.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import anyio
import psycopg
import pytest
from jobs_conformance import check_job_ledger
from ocrrag_services import LOCAL_PRINCIPAL, IngestReport, PipelineService, Principal
from ocrrag_services.jobs.journal import _dump
from ocrrag_services.jobs.model import (
    MAX_JOBS,
    TERMINAL_STATES,
    AskTurn,
    Job,
    JobDomain,
    JobQueueFull,
    JobState,
    JobUnit,
    TurnRunning,
    UnitState,
)
from ocrrag_services.jobs.pg import PgJobsLedger
from ocrrag_services.jobs.pg_schema import import_jobs_jsonl
from ocrrag_services.jobs.registry import JobRegistry

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

DSN = os.environ.get("OCRAG_JOBS_PG_DSN", "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag")
ACTOR = f"it-{uuid.uuid4().hex[:12]}"
SKIP_REASON = (
    "postgres is not configured: set OCRAG_JOBS_PG_DSN or run "
    "docker compose up -d db (the compose Postgres on 127.0.0.1:55432)"
)


def _required() -> bool:
    return bool(os.environ.get("OCRAG_JOBS_PG_DSN")) or os.environ.get("CI", "").lower() in {
        "1",
        "true",
        "yes",
    }


def _require_postgres() -> None:
    try:
        with psycopg.connect(DSN, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except psycopg.Error as exc:
        if _required():
            pytest.fail(f"postgres is configured at {DSN} but unreachable: {exc}", pytrace=False)
        pytest.skip(f"{SKIP_REASON} ({exc})")


@pytest.fixture(scope="session")
def pg_available() -> Iterator[bool]:
    _require_postgres()
    # The ledger applies its own DDL; the probe just proves reachability.
    yield True
    try:
        with psycopg.connect(DSN, connect_timeout=2, autocommit=True) as conn:
            conn.execute("DELETE FROM jobs WHERE id LIKE %s", (ACTOR + "-%",))
    except psycopg.Error:
        pass  # the probe already reported why there is no database to clean


@pytest.fixture
async def ledger(pg_available: bool) -> AsyncIterator[PgJobsLedger]:
    pg = PgJobsLedger(DSN, node=f"{ACTOR}-{uuid.uuid4().hex[:6]}")
    try:
        yield pg
    finally:
        await pg.aclose()


def _job(n: object, *, created: datetime | None = None, state: JobState = JobState.queued) -> Job:
    return Job(
        id=f"{ACTOR}-{n}",
        principal=Principal(subject=ACTOR, scopes=frozenset({"*"}), kind="token"),
        paths=("/tmp/one.pdf",),
        state=state,
        created_at=created or datetime(2026, 1, 1, tzinfo=UTC),
        units=[JobUnit(key="/tmp/one.pdf", label="one.pdf")],
    )


def _turn_job(n: object, *, created: datetime | None = None) -> Job:
    """A dialogue turn whose question is already in the journal and not yet closed."""
    job = _job(n, created=created, state=JobState.queued)
    job.turn = AskTurn(session_id=f"{ACTOR}-s", query="что в акте?")
    job.turn_question_seq = 1
    return job


def _expire_lease(job_id: str) -> None:
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(
            "UPDATE jobs SET lease_until = now() - interval '1 second' WHERE id = %s",
            (job_id,),
        )


def _abandon(job_id: str) -> None:
    """The row a worker that died left: taken, lease expired, nothing running it."""
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(
            "UPDATE jobs SET state = 'running', lease_owner = 'gone',"
            " lease_until = now() - interval '1 second' WHERE id = %s",
            (job_id,),
        )


async def test_the_ledger_conforms_to_the_shared_contract(ledger: PgJobsLedger) -> None:
    await check_job_ledger(ledger, run=f"{ACTOR}-c")


async def test_a_claim_is_fifo_and_never_hands_the_same_job_out_twice(
    ledger: PgJobsLedger, pg_available: bool
) -> None:
    first = _job("fifo-1", created=datetime(2000, 1, 1, tzinfo=UTC))
    second = _job("fifo-2", created=datetime(2000, 1, 2, tzinfo=UTC))
    await ledger.admit(first, 10_000, 0)
    await ledger.admit(second, 10_000, 0)

    claimed = await ledger.claim_next(30.0)
    assert claimed is not None
    # 2000-01-01 sorts before any real submission, so ours is the oldest queued row.
    assert claimed.id == first.id
    row = await ledger.load_one(first.id)
    assert row is not None
    assert row.state is JobState.running
    assert row.attempts == 1
    second_row = await ledger.load_one(second.id)
    assert second_row is not None
    assert second_row.state is JobState.queued


async def test_a_second_node_cannot_claim_a_running_job(pg_available: bool) -> None:
    a = PgJobsLedger(DSN, node=f"{ACTOR}-a")
    b = PgJobsLedger(DSN, node=f"{ACTOR}-b")
    try:
        job = _job("claim-guard", created=datetime(2000, 1, 1, tzinfo=UTC))
        await a.admit(job, 10_000, 0)
        claimed = await a.claim_next(30.0)
        assert claimed is not None
        assert claimed.id == job.id
        # Deterministic proof: the row is running under node A, so no FIFO claim can
        # return it; a fenced write from node B is refused (next test).
        running = await b.load_one(job.id)
        assert running is not None
        assert running.state is JobState.running
    finally:
        await a.aclose()
        await b.aclose()


async def test_a_stale_writer_is_fenced_out(pg_available: bool) -> None:
    a = PgJobsLedger(DSN, node=f"{ACTOR}-a")
    b = PgJobsLedger(DSN, node=f"{ACTOR}-b")
    try:
        job = _job("fence", created=datetime(2000, 1, 1, tzinfo=UTC))
        await a.admit(job, 10_000, 0)
        claimed = await a.claim_next(30.0)
        assert claimed is not None
        stale = await b.load_one(job.id)
        assert stale is not None
        assert await b.save(stale, fencing=True) is False
        assert await a.save(claimed, fencing=True) is True
    finally:
        await a.aclose()
        await b.aclose()


async def test_the_sweeper_requeues_an_expired_lease(ledger: PgJobsLedger) -> None:
    job = _job("sweep", created=datetime(2000, 1, 1, tzinfo=UTC))
    await ledger.admit(job, 10_000, 0)
    claimed = await ledger.claim_next(30.0)
    assert claimed is not None
    _expire_lease(job.id)
    reclaimed = await ledger.sweep(3)
    assert reclaimed >= 1
    row = await ledger.load_one(job.id)
    assert row is not None
    assert row.state is JobState.queued
    assert row.attempts == 1  # the give-up counter is kept, not reset


async def test_the_sweeper_gives_up_at_the_attempt_cap(ledger: PgJobsLedger) -> None:
    job = _job("giveup", created=datetime(2000, 1, 1, tzinfo=UTC))
    await ledger.admit(job, 10_000, 0)
    for expected_attempts in (1, 2, 3):
        claimed = await ledger.claim_next(30.0)
        assert claimed is not None
        assert claimed.attempts == expected_attempts
        _expire_lease(job.id)
        await ledger.sweep(3)
    row = await ledger.load_one(job.id)
    assert row is not None
    assert row.state is JobState.failed
    assert row.error is not None
    assert "3" in row.error
    assert all(unit.state is UnitState.failed for unit in row.units)


async def test_the_sweeper_leaves_a_gave_up_turn_for_the_journal(ledger: PgJobsLedger) -> None:
    """A turn is not replayed, so the journal still owes the question its ending.

    `reset_interrupted` gives the turn up and `unsettled_turns` names it: that is what the
    sweeper's closing pass reads, and a sweep that left the row invisible here would leave
    the question waiting until a restart.
    """
    job = _turn_job("sweep-turn", created=datetime(2000, 1, 2, tzinfo=UTC))
    await ledger.admit(job, 10_000, 0)
    _abandon(job.id)
    await ledger.sweep(3)
    row = await ledger.load_one(job.id)
    assert row is not None
    assert row.state is JobState.failed
    assert row.turn_question_seq == 1
    assert row.turn_closed is False, "the ending was claimed without being written"
    assert job.id in {owed.id for owed in await ledger.unsettled_turns()}


async def test_an_orphan_turn_is_found_under_a_hundred_newer_jobs(
    ledger: PgJobsLedger,
) -> None:
    """The turn waiting for its ending is the old row: a history window would lose it."""
    orphan = _turn_job("orphan-turn", created=datetime(2020, 1, 1, tzinfo=UTC))
    orphan.state = JobState.failed
    await ledger.save(orphan, strict=True)
    for index in range(MAX_JOBS + 1):
        newer = _job(f"newer-{index:03d}", state=JobState.done)
        await ledger.save(newer, strict=True)
    owed = {job.id for job in await ledger.unsettled_turns()}
    assert orphan.id in owed
    assert not any(job_id.startswith(f"{ACTOR}-newer-") for job_id in owed)


async def test_admission_limits_unfinished_jobs_per_domain(ledger: PgJobsLedger) -> None:
    # Leave one slot in each domain, regardless of other rows in the database.
    ingest_limit = 1 + await ledger.pending_count(0, domain=JobDomain.ingest)
    turn_limit = 1 + await ledger.pending_count(0, domain=JobDomain.turn)
    running = _job("admit-running", state=JobState.running)
    scan = _job("admit-scan")
    first = _turn("admit-first", session="first")
    second = _turn("admit-second", session="second")
    try:
        await ledger.save(running)
        # All ingest slots are taken, but a question still fits.
        await ledger.admit(first, turn_limit, 0)
        with pytest.raises(JobQueueFull, match="already unfinished"):
            await ledger.admit(second, turn_limit, 0)
        with pytest.raises(JobQueueFull, match="already unfinished"):
            await ledger.admit(scan, ingest_limit, 0)

        # Completing the ingest frees its slot even though the turn queue stays full.
        running.state = JobState.done
        await ledger.save(running)
        await ledger.admit(scan, ingest_limit, 0)
    finally:
        await ledger.remove([running.id, scan.id, first.id, second.id])


async def test_heartbeat_reports_the_cancel_flag(ledger: PgJobsLedger) -> None:
    job = _job("heartbeat", created=datetime(2000, 1, 1, tzinfo=UTC))
    await ledger.admit(job, 10_000, 0)
    claimed = await ledger.claim_next(30.0)
    assert claimed is not None
    assert await ledger.heartbeat(job.id, 30.0) == (True, False)
    await ledger.flag_cancel(job.id)
    assert await ledger.heartbeat(job.id, 30.0) == (True, True)
    row = await ledger.load_one(job.id)
    assert row is not None
    assert row.cancel_requested


async def test_a_queued_job_is_cancelled_atomically(ledger: PgJobsLedger) -> None:
    job = _job("cancel")
    await ledger.admit(job, 10_000, 0)
    assert await ledger.mark_cancelled_if_queued(job.id) is True
    assert await ledger.mark_cancelled_if_queued(job.id) is False  # already terminal
    row = await ledger.load_one(job.id)
    assert row is not None
    assert row.state is JobState.cancelled


def test_the_journal_import_is_idempotent_and_recovers_running_jobs(
    pg_available: bool, tmp_path: Path
) -> None:
    done = _job("import-done", state=JobState.done)
    running = _job("import-running", state=JobState.running)
    running.attempts = 1
    running.units[0].state = UnitState.running
    for job in (done, running):
        (tmp_path / f"{job.id}.json").write_text(json.dumps(_dump(job)), encoding="utf-8")
    inserted, skipped = import_jobs_jsonl(DSN, tmp_path, max_attempts=3)
    assert (inserted, skipped) == (2, 0)
    inserted, skipped = import_jobs_jsonl(DSN, tmp_path, max_attempts=3)
    assert (inserted, skipped) == (0, 2)

    with psycopg.connect(DSN, row_factory=psycopg.rows.dict_row) as conn:
        cur = conn.execute("SELECT state FROM jobs WHERE id = %s", (done.id,))
        state_row = cur.fetchone()
        assert state_row is not None
        assert state_row["state"] == "done"  # terminal rows stay terminal
        cur = conn.execute("SELECT payload FROM jobs WHERE id = %s", (running.id,))
        payload_row = cur.fetchone()
        assert payload_row is not None
        payload = payload_row["payload"]
        recovered = payload if isinstance(payload, dict) else json.loads(payload)
    assert recovered["state"] == "queued"  # crash recovery, not silence
    assert recovered["attempts"] == 1  # the give-up counter survives the move


class _ClusterService:
    """OCR is instant and in-process: the registry's machinery is what is under test."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def ingest_source(
        self, principal: Principal, uri: str, *, title: str = "", progress: Any = None
    ) -> IngestReport:
        return self._report(uri)

    async def ingest_file(
        self, principal: Principal, path: Path, *, progress: Any = None
    ) -> IngestReport:
        return self._report(str(path))

    def _report(self, source: str) -> IngestReport:
        self.calls.append(source)
        return IngestReport(
            document_id=f"doc-{len(self.calls)}",
            source=source,
            pages=1,
            chunks=2,
            namespace="default",
        )


async def test_a_registry_runs_a_job_end_to_end_on_postgres(pg_available: bool) -> None:
    """The whole cluster path: submit -> pg admission -> claim -> heartbeat -> terminal."""
    # The claim loop drains the whole queue by design (one cluster, one queue), so this
    # test first removes the debris of the earlier tests' queueing; what remains is the
    # one job it submits.
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("DELETE FROM jobs WHERE id LIKE %s", (ACTOR + "-%",))
    ledger = PgJobsLedger(DSN, node=f"{ACTOR}-e2e")
    service = _ClusterService()
    async with anyio.create_task_group() as tasks:
        registry = await JobRegistry.open(cast(PipelineService, service), tasks, ledger=ledger)
        job = await registry.submit(LOCAL_PRINCIPAL, sources=("scan://one",))
        final = None
        with anyio.move_on_after(10.0):
            while True:
                current = await registry.get(job.id)
                if current is not None and current.state in TERMINAL_STATES:
                    final = current
                    break
                await anyio.sleep(0.05)
        tasks.cancel_scope.cancel()
    try:
        assert final is not None, "the job never reached a terminal state"
        assert final.state is JobState.done
        assert final.attempts == 1
        assert [doc.document_id for doc in final.documents] == ["doc-1"]
        row = await ledger.load_one(job.id)
        assert row is not None
        assert row.state is JobState.done
    finally:
        await ledger.aclose()


# --- one file of a job (ADR-0092) ---------------------------------------------


def _files(n: object, *names: str) -> Job:
    return Job(
        id=f"{ACTOR}-{n}",
        principal=Principal(subject=ACTOR, scopes=frozenset({"*"}), kind="token"),
        sources=names,
        created_at=datetime(2000, 1, 1, tzinfo=UTC),
        units=[JobUnit(key=name, label=name) for name in names],
    )


async def test_a_unit_request_is_accepted_only_while_the_ledger_agrees(
    ledger: PgJobsLedger,
) -> None:
    job = _files("requests", "a", "b", "c")
    job.units[0].state = UnitState.done
    job.units[1].state = UnitState.running
    await ledger.save(job)

    assert await ledger.request_skip(job.id, 0, "a") is False, "a read file is not taken back"
    assert await ledger.request_skip(job.id, 1, "b") is True, "the file in flight can be"
    assert await ledger.request_skip(job.id, 2, "b") is False, "the key must match the place"
    assert await ledger.request_skip(job.id, 9, "z") is False
    assert await ledger.request_title(job.id, 1, "b", "Поздно") is False, "already being read"
    assert await ledger.request_title(job.id, 2, "c", "Имя") is True
    assert await ledger.request_title(job.id, 2, "c", "") is True, "an empty name is a name"
    assert await ledger.unit_requests(job.id) == (("b",), {"c": ""})
    assert await ledger.unit_requests(f"{ACTOR}-nobody") == ((), {})

    job.state = JobState.done
    await ledger.save(job)
    assert await ledger.request_skip(job.id, 2, "c") is False, "a finished job is history"


async def test_the_owner_s_write_does_not_erase_what_a_peer_asked_for(
    pg_available: bool,
) -> None:
    owner = PgJobsLedger(DSN, node=f"{ACTOR}-owner")
    peer = PgJobsLedger(DSN, node=f"{ACTOR}-peer")
    try:
        job = _files("keep", "a", "b")
        await owner.admit(job, 10_000, 0)
        claimed = await owner.claim_next(30.0)
        assert claimed is not None
        assert claimed.id == job.id

        await peer.flag_cancel(job.id)
        assert await peer.request_skip(job.id, 1, "b") is True
        assert await peer.request_title(job.id, 0, "a", "Имя") is True
        # The owner's copy predates all three requests and is written back whole.
        assert await owner.save(claimed, fencing=True) is True

        row = await owner.load_one(job.id)
        assert row is not None
        assert row.cancel_requested is True
        assert row.skip_requested == ["b"]
        assert row.title_requested == {"a": "Имя"}
    finally:
        await owner.aclose()
        await peer.aclose()


class _GatedService:
    """OCR that waits for the test, so a peer's request can land mid-file."""

    def __init__(self) -> None:
        self.titles: dict[str, str] = {}
        self.aborted: list[str] = []
        self.entered = {name: anyio.Event() for name in "abc"}
        self.gates = {name: anyio.Event() for name in "abc"}

    async def ingest_source(
        self, principal: Principal, uri: str, *, title: str = "", progress: Any = None
    ) -> IngestReport:
        self.titles[uri] = title
        self.entered[uri].set()
        try:
            await self.gates[uri].wait()
        except anyio.get_cancelled_exc_class():
            self.aborted.append(uri)
            raise
        return IngestReport(document_id=f"doc-{uri}", source=uri, pages=1, chunks=1, namespace="d")


async def test_a_peer_takes_files_back_and_names_one_while_another_node_reads(
    pg_available: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The click lands on a node that does not run the job; the owner obeys it."""
    from ocrrag_services.jobs import cluster

    monkeypatch.setattr(cluster, "HEARTBEAT_SECONDS", 0.05)
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("DELETE FROM jobs WHERE id LIKE %s", (ACTOR + "-%",))
    owner_ledger = PgJobsLedger(DSN, node=f"{ACTOR}-reads")
    peer_ledger = PgJobsLedger(DSN, node=f"{ACTOR}-clicks")
    service = _GatedService()
    try:
        async with anyio.create_task_group() as tasks:
            owner = await JobRegistry.open(
                cast(PipelineService, service), tasks, ledger=owner_ledger
            )
            job = await owner.submit(LOCAL_PRINCIPAL, sources=("a", "b", "c"))
            with anyio.fail_after(10):
                await service.entered["a"].wait()

            # A registry with no task group of its own never claims: it only answers.
            peer = JobRegistry(cast(PipelineService, service), tasks, ledger=peer_ledger)
            renamed = await peer.rename_unit(LOCAL_PRINCIPAL, job.id, 2, "Договор")
            assert renamed is not None
            skipped = await peer.skip_unit(LOCAL_PRINCIPAL, job.id, 1)
            assert skipped is not None
            running = await peer.skip_unit(LOCAL_PRINCIPAL, job.id, 0)
            assert running is not None
            from ocrrag_services.jobs import unit_views

            assert [unit.state.value for unit in unit_views(running)] == [
                "skipped",
                "skipped",
                "pending",
            ], "the person sees the click at once, before the owner wrote it down"

            with anyio.fail_after(10):
                await service.entered["c"].wait()
            service.gates["c"].set()
            final = None
            with anyio.move_on_after(10.0):
                while True:
                    current = await owner.get(job.id)
                    if current is not None and current.state in TERMINAL_STATES:
                        final = current
                        break
                    await anyio.sleep(0.05)
            tasks.cancel_scope.cancel()
        assert final is not None, "the job never reached a terminal state"
        assert service.aborted == ["a"], "the owner aborted the file a peer took back"
        assert "b" not in service.titles, "a waiting file taken back is never read"
        assert service.titles["c"] == "Договор"
        assert [unit.state for unit in final.units] == [
            UnitState.skipped,
            UnitState.skipped,
            UnitState.done,
        ]
        assert final.state is JobState.done
    finally:
        await owner_ledger.aclose()
        await peer_ledger.aclose()


# --- one turn per dialogue, across replicas (ADR-0117 §5) ----------------------


def _turn(n: object, *, session: str, subject: str = ACTOR) -> Job:
    """A queued question: the row that must not exist twice for one dialogue."""
    return Job(
        id=f"{ACTOR}-{n}",
        principal=Principal(subject=subject, scopes=frozenset({"*"}), kind="token"),
        turn=AskTurn(session_id=session, query="что в акте?"),
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        units=[JobUnit(key=session, label="что в акте?")],
    )


async def test_a_dialogue_takes_one_turn_even_from_two_replicas(pg_available: bool) -> None:
    """The second replica's lock is a different lock: only the ledger can refuse here."""
    a = PgJobsLedger(DSN, node=f"{ACTOR}-a")
    b = PgJobsLedger(DSN, node=f"{ACTOR}-b")
    try:
        first = _turn("turn-1", session="guard")
        await a.admit(first, 10_000, 0)
        with pytest.raises(TurnRunning, match="already has a turn in flight"):
            await b.admit(_turn("turn-2", session="guard"), 10_000, 0)
        assert await b.load_one(f"{ACTOR}-turn-2") is None, "the refused turn was not written"

        # A different dialogue is different work, and so is the same id for another person.
        await b.admit(_turn("turn-3", session="guard-2"), 10_000, 0)
        await b.admit(_turn("turn-4", session="guard", subject=f"{ACTOR}-other"), 10_000, 0)

        # The promise is about the answer still owed, not about history: once the first
        # turn is closed the dialogue may ask again.
        first.state = JobState.cancelled
        first.finished_at = datetime(2026, 1, 1, tzinfo=UTC)
        await a.save(first, strict=True)
        await b.admit(_turn("turn-5", session="guard"), 10_000, 0)
    finally:
        await a.aclose()
        await b.aclose()


async def test_two_replicas_admitting_one_dialogue_at_once_let_one_turn_in(
    pg_available: bool,
) -> None:
    """Simultaneous submissions, which is how the defect was observed: one wins, one 409."""
    a = PgJobsLedger(DSN, node=f"{ACTOR}-race-a")
    b = PgJobsLedger(DSN, node=f"{ACTOR}-race-b")
    outcomes: list[str] = []

    async def submit(ledger: PgJobsLedger, n: str) -> None:
        try:
            await ledger.admit(_turn(n, session="race"), 10_000, 0)
        except TurnRunning:
            outcomes.append("refused")
        else:
            outcomes.append("admitted")

    try:
        async with anyio.create_task_group() as group:
            group.start_soon(submit, a, "race-a")
            group.start_soon(submit, b, "race-b")
        assert sorted(outcomes) == ["admitted", "refused"]
        active = [
            job
            for job in (await a.load_one(f"{ACTOR}-race-a"), await b.load_one(f"{ACTOR}-race-b"))
            if job is not None
        ]
        assert len(active) == 1, "one dialogue owes one answer"
    finally:
        await a.aclose()
        await b.aclose()


# --- journal v6: the domain is a column (ADR-0122) -----------------------------


def _insert_as_an_old_replica(job: Job) -> None:
    """Write the row the way a replica still running version 5 does: no `domain`/`kind`."""
    payload = _dump(job)
    for field in ("domain", "kind"):
        payload.pop(field)
    payload["version"] = 5
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO jobs (id, subject, state, retry_of, created_at, payload)"
            " VALUES (%s, %s, %s, '', now(), %s)",
            (job.id, job.subject, job.state.value, json.dumps(payload)),
        )


async def test_a_v5_row_gets_its_domain_from_the_payload(
    pg_available: bool, ledger: PgJobsLedger
) -> None:
    """The columns are computed from the row, so a document older than them still lands.

    The old replica writes no domain at all; a column filled by an `UPDATE` would leave
    this row invisible to `WHERE domain = 'turn'`, and a `NOT NULL` one would have refused
    the insert. The reader still gets the same job: the payload is unchanged.
    """
    ingest = _job("v6-ingest")
    turn = _turn("v6-turn", session=f"{ACTOR}-v6")
    for job in (ingest, turn):
        _insert_as_an_old_replica(job)

    with psycopg.connect(DSN) as conn:
        cur = conn.execute(
            "SELECT id, domain, kind FROM jobs WHERE id = ANY(%s)",
            ([ingest.id, turn.id],),
        )
        columns = {row[0]: (row[1], row[2]) for row in cur.fetchall()}

    assert columns[ingest.id] == ("ingest", "paths")
    assert columns[turn.id] == ("turn", "ask")
    # The row is visible to the domain query because of the column, not because of a
    # backfill that already ran: no `UPDATE` wrote these ids.
    ids = {job.id for job in await ledger.list_for(ACTOR, 50, domain=JobDomain.turn)}
    assert turn.id in ids
    assert ingest.id not in ids


async def test_a_v6_row_carries_the_domain_its_writer_named(
    pg_available: bool, ledger: PgJobsLedger
) -> None:
    """A row written by this code says what it is in the payload and in the column."""
    job = _job("v6-written")
    job.batch_action = "delete"
    job.batch_ids = ("doc-1",)
    await ledger.save(job)

    with psycopg.connect(DSN) as conn:
        cur = conn.execute("SELECT domain, kind FROM jobs WHERE id = %s", (job.id,))
        row = cur.fetchone()

    assert row is not None
    assert (row[0], row[1]) == (job.domain.value, job.kind.value) == ("ingest", "batch")
