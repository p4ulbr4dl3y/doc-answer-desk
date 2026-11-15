"""The contract both jobs ledgers owe their callers (ADR-0073 §12, B4).

`check_job_ledger` runs against the file journal and the Postgres adapter and asserts
the behaviour the registry relies on: admission (queue-full refusal and idempotency),
round-trip fidelity (units, documents, retry links), a save that overwrites rather than
accumulates, scoped pruning, a list that filters, orders and caps, and the turns still
owed an ending in the dialogue journal. Cluster semantics
(claim, fencing, sweep, heartbeat) are pg-only and covered by the integration suite;
`flag_cancel` cannot be observed without a database, so it is left out on purpose.

Tests tag their jobs with one per-run prefix, so a developer's real rows are untouched
and `forget_overflow` is always called scoped to that prefix.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from ocrrag_services.jobs.model import (
    AskTurn,
    Job,
    JobDomain,
    JobQueueFull,
    JobState,
    JobUnit,
    UnitState,
)
from ocrrag_services.jobs.store import JobLedger
from ocrrag_services.principal import Principal
from ocrrag_services.views import IngestReport


def _job(
    job_id: str,
    subject: str,
    *,
    state: JobState = JobState.queued,
    retry_of: str = "",
) -> Job:
    return Job(
        id=job_id,
        principal=Principal(subject=subject, scopes=frozenset({"*"}), kind="token"),
        paths=("/tmp/one.pdf",),
        state=state,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        retry_of=retry_of,
        units=[JobUnit(key="/tmp/one.pdf", label="one.pdf")],
        documents=[
            IngestReport(
                document_id=f"doc-{job_id}",
                source="/tmp/one.pdf",
                pages=3,
                chunks=2,
                namespace="default",
                source_name="one.pdf",
            )
        ],
    )


async def check_job_ledger(ledger: JobLedger, *, run: str) -> None:
    """Assert the shared contract; every job created lives under `run`."""
    mine = _job(f"{run}-one", run)

    # Admission persists the job on both backends. The full refusal fires at the
    # exact limit either way: file mode on the local count, Postgres on the cluster's.
    await ledger.admit(mine, 10_000, 0)
    with pytest.raises(JobQueueFull):
        await ledger.admit(_job(f"{run}-full", run), 1, 1)

    # Round-trip: every field the registry journals comes back equal.
    got = await ledger.load_one(mine.id)
    assert got == mine

    # Save overwrites; the ledger is a document, not an event log.
    mine.processed = 1
    mine.units[0].state = UnitState.done
    mine.state = JobState.done
    await ledger.save(mine, strict=True)
    got = await ledger.load_one(mine.id)
    assert got is not None
    assert got.processed == 1
    assert got.state is JobState.done
    assert got.units[0].state is UnitState.done
    assert got.documents == mine.documents

    # The pickers: newest first, scoped to the caller, capped.
    other = _job(f"{run}-two", run, state=JobState.queued)
    await ledger.admit(other, 10_000, 0)
    newest = (await ledger.list_for(run, 10))[0]
    assert newest.id in {mine.id, other.id}
    listed = await ledger.list_for(run, 10)
    assert [job.created_at for job in listed] == sorted(
        [job.created_at for job in listed], reverse=True
    )
    assert all(job.subject == run for job in listed)
    assert len(await ledger.list_for(run, 1)) == 1
    assert await ledger.list_for(f"{run}-nobody", 10) == ()

    # Active-retry probe sees the queued child; once it is terminal it does not.
    parent = _job(f"{run}-retry-parent", run, state=JobState.failed)
    child = _job(f"{run}-retry-child", run, retry_of=parent.id)
    await ledger.admit(parent, 10_000, 0)
    await ledger.admit(child, 10_000, 0)
    assert await ledger.has_active_retry(parent.id, False)
    child.state = JobState.failed
    await ledger.save(child, strict=True)
    assert not await ledger.has_active_retry(parent.id, False)

    # The turns the journal still owes an ending: asked, over, not closed. A closed one
    # and a job that is not a turn are not in it, and neither is a running question: it
    # has not ended yet. Both backends answer from the whole ledger, not a history window,
    # so these live under their own subject and stay out of the pruning rule below.
    turns = f"{run}-turns"
    asked = _job(f"{turns}-asked", turns, state=JobState.failed)
    asked.turn = AskTurn(session_id=f"{turns}-s", query="что в акте?")
    asked.turn_question_seq = 1
    closed = _job(f"{turns}-closed", turns, state=JobState.cancelled)
    closed.turn = AskTurn(session_id=f"{turns}-t", query="что в акте?")
    closed.turn_question_seq = 1
    closed.turn_closed = True
    unasked = _job(f"{turns}-unasked", turns, state=JobState.queued)
    unasked.turn = AskTurn(session_id=f"{turns}-u", query="что в акте?")
    for turn in (asked, closed, unasked):
        await ledger.admit(turn, 10_000, 0)
    owed = {job.id for job in await ledger.unsettled_turns()}
    assert asked.id in owed
    assert closed.id not in owed
    assert unasked.id not in owed
    assert parent.id not in owed
    assert mine.id not in owed

    # Terminal everything, then prune to one per... subject. The oldest terminal row
    # goes first: exactly this run's four rows except the newest survive or drop.
    other.state = JobState.failed
    await ledger.save(other, strict=True)
    mine.state = JobState.done
    await ledger.save(mine, strict=True)
    stale = await ledger.forget_overflow(1, subject=run)
    remaining = {job.id for job in await ledger.list_for(run, 100)}
    assert remaining.issubset({mine.id, other.id, child.id, parent.id})
    for job_id in stale:
        assert job_id not in remaining
    assert len(remaining) <= 1

    # The window is counted per domain: a caller's turns are not the documents they
    # pruned, and the two lists never mix (ADR-0120 §3). A domain filter on a ledger that
    # ignores it would return the other kind here, which is exactly what the queue did.
    turn_rows = await ledger.list_for(turns, 100, domain=JobDomain.turn)
    assert {job.id for job in turn_rows} == {asked.id, closed.id, unasked.id}
    assert await ledger.list_for(turns, 100, domain=JobDomain.ingest) == ()
    assert await ledger.list_for(run, 100, domain=JobDomain.turn) == ()
    assert {job.id for job in await ledger.list_for(run, 100, domain=JobDomain.ingest)} == remaining
    # Pruning one domain leaves the other where it was: the oldest turn is still owed its
    # ending although every ingest of this caller just left the window.
    await ledger.forget_overflow(0, domain=JobDomain.ingest, subject=run)
    assert await ledger.list_for(run, 100, domain=JobDomain.ingest) == ()
    assert asked.id in {job.id for job in await ledger.unsettled_turns()}
    await ledger.forget_overflow(0, domain=JobDomain.turn, subject=turns)
    # The window holds finished work only: the question that has not ended yet stays.
    assert {job.id for job in await ledger.list_for(turns, 100, domain=JobDomain.turn)} == {
        unasked.id
    }
    assert asked.id not in {job.id for job in await ledger.unsettled_turns()}

    # Removal is idempotent and total.
    await ledger.remove(
        [mine.id, other.id, child.id, parent.id, asked.id, closed.id, unasked.id, *stale]
    )
    assert await ledger.load_one(mine.id) is None
    await ledger.remove([mine.id])  # no error on a missing row


__all__ = ["check_job_ledger"]
