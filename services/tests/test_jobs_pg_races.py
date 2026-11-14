"""Two writers on one row of the Postgres ledger, in the order that used to lose (F-27),
and the two lanes one queue is claimed by (ADR-0119 §5).

Each race here is driven, not waited for: one side's transaction is held open by the
test, the other side runs against it, and the outcome is read after both committed. No
sleep and no retry loop — a test that needs luck to fail proves nothing when it passes.
"""

from __future__ import annotations

from datetime import UTC, datetime

import anyio
import psycopg
import pytest
from ocrrag_services.jobs.model import JobState
from ocrrag_services.jobs.pg import PgJobsLedger
from test_jobs_pg import (  # noqa: F401 - `ledger` and `pg_available` are fixtures
    DSN,
    _expire_lease,
    _job,
    _turn_job,
    ledger,
    pg_available,
)

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

LEASE_S = 30.0
# Long enough for a round-trip, short enough to fail fast: a sweep that waits on the
# row lock is the old behaviour, and it would wait for as long as the test let it.
NO_WAIT_S = 5.0


async def test_a_heartbeat_in_flight_keeps_the_job_from_the_sweeper(
    ledger: PgJobsLedger,  # noqa: F811
) -> None:
    job = _job("race-heartbeat", created=datetime(2000, 1, 3, tzinfo=UTC))
    await ledger.admit(job, 10_000, 0)
    claimed = await ledger.claim_next(LEASE_S)
    assert claimed is not None
    assert claimed.id == job.id
    _expire_lease(job.id)

    # The owner's heartbeat: the lease is renewed, the transaction has not committed.
    with psycopg.connect(DSN) as owner:
        renewed = owner.execute(
            "UPDATE jobs SET lease_until = now() + interval '30 seconds'"
            " WHERE id = %s AND state = 'running' AND lease_owner = %s",
            (job.id, ledger.node),
        )
        assert renewed.rowcount == 1

        with anyio.fail_after(NO_WAIT_S):
            await ledger.sweep(3)
        owner.commit()

    row = await ledger.load_one(job.id)
    assert row is not None
    assert row.state is JobState.running, "a job with a live owner is not requeued"
    still_owner, _ = await ledger.heartbeat(job.id, LEASE_S)
    assert still_owner, "the owner the heartbeat confirmed is the owner the ledger has"


async def test_a_sweep_in_flight_tells_the_late_heartbeat_it_lost_the_job(
    ledger: PgJobsLedger,  # noqa: F811
) -> None:
    job = _job("race-sweep", created=datetime(2000, 1, 4, tzinfo=UTC))
    await ledger.admit(job, 10_000, 0)
    claimed = await ledger.claim_next(LEASE_S)
    assert claimed is not None
    assert claimed.id == job.id
    _expire_lease(job.id)

    assert await ledger.sweep(3) >= 1

    # The owner wakes up after the sweep took the job back: it must be told so, or it
    # goes on writing a job that is already queued for somebody else.
    still_owner, _ = await ledger.heartbeat(job.id, LEASE_S)
    assert not still_owner
    row = await ledger.load_one(job.id)
    assert row is not None
    assert row.state is JobState.queued


async def test_a_lane_claims_only_its_own_kind(ledger: PgJobsLedger) -> None:  # noqa: F811
    # Older than anything another test left queued, so "the oldest" is unambiguous.
    scan = _job("lane-ingest", created=datetime(1999, 1, 1, tzinfo=UTC))
    question = _turn_job("lane-turn", created=datetime(1999, 1, 2, tzinfo=UTC))
    await ledger.admit(scan, 10_000, 0)
    await ledger.admit(question, 10_000, 0)

    # The ingest is older, and the turn lane still does not take it.
    answered = await ledger.claim_next(LEASE_S, turns=True)
    assert answered is not None
    assert answered.id == question.id
    read = await ledger.claim_next(LEASE_S, turns=False)
    assert read is not None
    assert read.id == scan.id
