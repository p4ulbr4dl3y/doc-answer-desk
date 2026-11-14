"""The two background loops of a Postgres-backed registry (ADR-0073 §4, B4).

Kept out of `job_registry` so the god-file gate stays honest. `claim_loop` is what makes
several replicas one queue: it claims the oldest queued job with `FOR UPDATE SKIP LOCKED`
(the wake event makes a local insert instant, the poll covers other nodes) and runs one
job at a time — one worker per node (ADR-0073 §9). `sweep_loop` is the crash path: a job
whose lease expired is queued again, a queue that already reached the attempt cap fails
honestly, and a dialogue turn it gave up (never replayed) is closed in the journal by
whichever replica can write one. `heartbeat` refreshes a running job's lease and surfaces
a cancel another node assessed. Neither loop exists in file mode; the file ledger reports
`supports_leases` False and the registry never starts them.
"""

from __future__ import annotations

import logging
from typing import Any

import anyio

from .unit_ops import absorb

log = logging.getLogger(__name__)

LEASE_SECONDS = 30.0
HEARTBEAT_SECONDS = 5.0
SWEEP_SECONDS = 5.0
CLAIM_POLL_SECONDS = 2.0


async def claim_loop(registry: Any, *, poll_seconds: float = CLAIM_POLL_SECONDS) -> None:
    """Claim and run queued work, one job at a time.

    `registry` is the `JobRegistry` being served; it is typed as `Any` to keep
    this module free of an import cycle with `job_registry`.
    """
    while True:
        try:
            job = await registry._ledger.claim_next(LEASE_SECONDS)
        except Exception:
            log.exception("cannot claim the next ingest job")
            await anyio.sleep(poll_seconds)
            continue
        if job is not None:
            registry._jobs[job.id] = job
            await registry._run(job, claimed=True)
            continue
        # anyio's Event has no clear(): arm a fresh one for the next window. A submit
        # that lands between the claim and the arm sets the old event and is picked up
        # by the poll instead — a wake is a hint, the poll is the guarantee.
        registry._wake = anyio.Event()
        with anyio.move_on_after(poll_seconds):
            await registry._wake.wait()


async def sweep_once(registry: Any, max_attempts: int) -> int:
    """One sweep window: requeue dead leases, then pay the journal what it is owed.

    A turn is never replayed (`reset_interrupted` gives it up instead of re-asking), so the
    question it already wrote needs its ending here — the sweeper is the only process that
    knows the answer died. This pass runs on every window, not only when this node
    reclaimed something: the row may have been reset by a peer, and on a replica without a
    `ChatService` (`_close_orphan_turns` returns at once) the node that can write the
    journal is a different one, closing what the ledger already says is over (ADR-0117).
    """
    reclaimed = await registry._ledger.sweep(max_attempts)
    if reclaimed:
        log.info("requeued or failed %d interrupted ingest job(s)", reclaimed)
    try:
        await registry._close_orphan_turns()
    except Exception:
        log.exception("cannot close the turns the sweep gave up")
    return reclaimed


async def sweep_loop(registry: Any, max_attempts: int) -> None:
    """Requeue expired leases; give up queues that crashed enough, on every replica."""
    while True:
        await anyio.sleep(SWEEP_SECONDS)
        try:
            await sweep_once(registry, max_attempts)
        except Exception:
            log.exception("cannot sweep expired ingest jobs")


async def heartbeat(registry: Any, job: Any, scope: anyio.CancelScope) -> None:
    """Refresh the lease; stop the job when a peer asked to cancel or the lease is gone."""
    while True:
        await anyio.sleep(HEARTBEAT_SECONDS)
        try:
            still_owner, cancel_requested = await registry._ledger.heartbeat(job.id, LEASE_SECONDS)
        except Exception:
            log.exception("cannot heartbeat job %s", job.id)
            continue
        if cancel_requested:
            job.cancel_requested = True
            scope.cancel()
            return
        if not still_owner:
            log.warning("job %s lost its lease; another node owns it now", job.id)
            scope.cancel()
            return
        try:
            # A peer may have taken one file back: settle it, abort it if it is in flight.
            await absorb(registry, job)
        except Exception:
            log.exception("cannot read unit requests of job %s", job.id)


__all__ = [
    "CLAIM_POLL_SECONDS",
    "HEARTBEAT_SECONDS",
    "LEASE_SECONDS",
    "SWEEP_SECONDS",
    "claim_loop",
    "heartbeat",
    "sweep_loop",
    "sweep_once",
]
