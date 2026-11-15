"""Reading the ledger as one caller: which domain, which kinds, how many.

The queue endpoint is a window over history, and a window is a decision about permission
first: the caller sees their own subject unless they see every session, and the turn
domain is not on this surface at all (ADR-0121). Kept apart from the registry so the
admission rules and the reading rules do not grow into the same file.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence

from ..principal import Principal
from .model import MAX_INGEST_JOBS, MAX_TURN_JOBS, Job, JobDomain, JobKind
from .store import JobLedger

__all__ = ["list_jobs"]


async def list_jobs(
    principal: Principal,
    *,
    ledger: JobLedger | None,
    local: Mapping[str, Job],
    domain: JobDomain = JobDomain.ingest,
    kinds: Collection[JobKind] | None = None,
) -> tuple[Job, ...]:
    """This caller's jobs of one domain, newest first: an id is not the only secret.

    `ledger` is the shared one in Postgres mode, `None` when the node owns every job. The
    default domain is the queue's; asking for `turn` is the dialogue surface, and it needs
    the `ask` scope, because a question belongs to the person reading the answer.
    """
    principal.require("ingest" if domain is JobDomain.ingest else "ask")
    sees_all = principal.sees_every_session()
    limit = MAX_TURN_JOBS if domain is JobDomain.turn else MAX_INGEST_JOBS
    if ledger is not None:
        listed: Sequence[Job] = await ledger.list_for(
            None if sees_all else principal.subject, limit, domain=domain
        )
    else:
        listed = sorted(
            (
                job
                for job in local.values()
                if job.domain is domain and (sees_all or job.subject == principal.subject)
            ),
            key=lambda job: (job.created_at, job.id),
            reverse=True,
        )[:limit]
    if kinds is None:
        return tuple(listed)
    wanted = frozenset(kinds)
    return tuple(job for job in listed if job.kind in wanted)
