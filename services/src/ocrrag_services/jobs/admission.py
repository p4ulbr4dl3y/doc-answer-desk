"""Two decisions that read the ledger: how deep a domain may get, and how much it keeps.

Both are counted per domain (ADR-0120 §3): a queue of documents and a queue of questions
have separate budgets, and the finished history of one must not evict the other. The
functions take the ledger and the local mapping rather than the registry, so the rule has
one home and no import cycle.
"""

from __future__ import annotations

from collections.abc import Iterable, MutableMapping
from typing import TYPE_CHECKING

from .model import MAX_INGEST_JOBS, MAX_TURN_JOBS, Job, JobDomain, JobState

if TYPE_CHECKING:
    from .store import JobLedger

__all__ = ["MAX_PENDING_JOBS", "pending_count", "prune"]

# One worker makes a queue a promise about *when*: past this depth it promises nothing.
MAX_PENDING_JOBS = 32


def pending_count(jobs: Iterable[Job], *, domain: JobDomain) -> int:
    """Unfinished work this node has committed to, in one domain."""
    return sum(
        1
        for job in jobs
        if job.domain is domain and job.state in (JobState.queued, JobState.running)
    )


async def prune(ledger: JobLedger, local: MutableMapping[str, Job]) -> None:
    """Cap finished history per domain; the rule lives in the ledger.

    Two windows, two calls: a person who asked two hundred questions must not lose the
    history of the documents they ingested, and the other way round (ADR-0120).
    """
    stale: list[str] = []
    for domain, window in (
        (JobDomain.ingest, MAX_INGEST_JOBS),
        (JobDomain.turn, MAX_TURN_JOBS),
    ):
        stale.extend(await ledger.forget_overflow(window, domain=domain))
    for job_id in stale:
        local.pop(job_id, None)
