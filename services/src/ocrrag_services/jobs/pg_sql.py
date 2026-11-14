"""The statements apart from the ledger that runs them.

Three fragments and two decoders: what a query needs and what a row means. They live
here so `pg.py` stays a description of the state machine rather than a scroll of SQL,
and so the one place that decodes a jsonb payload has a name (`_jobs_from_rows`). The
fragments are `LiteralString`, not `str`: psycopg accepts only a literal as query text,
and a constant that crosses a module boundary loses that narrowing unless it says so.
"""

from __future__ import annotations

import logging
import os
import secrets
import socket
from collections.abc import Sequence
from typing import Any, Final, LiteralString

from .model import Job
from .pg_schema import row_to_job

log = logging.getLogger(__name__)

# One admission serializer per database: count-then-insert must not lose decisions
# between replicas (the last-admin rule used the same shape for keys).
_ADMIT_LOCK: Final[LiteralString] = "SELECT pg_advisory_xact_lock(hashtext('ocrrag:jobs:admit'))"
_PENDING: Final[LiteralString] = "state IN ('queued', 'running')"
# What peers asked for, as the row has it now; an absent key leaves the writer's value.
_KEEP_REQUESTS: Final[LiteralString] = (
    "jsonb_strip_nulls(jsonb_build_object("
    "'cancel_requested', CASE WHEN payload->>'cancel_requested' = 'true' THEN true END,"
    " 'skip_requested', payload->'skip_requested',"
    " 'title_requested', payload->'title_requested'))"
)


def default_node() -> str:
    """One owner per process: host and pid are unique enough for a lease."""
    return f"{socket.gethostname()}-{os.getpid()}-{secrets.token_hex(3)}"


def _jobs_from_rows(rows: Sequence[dict[str, Any]]) -> tuple[Job, ...]:
    """Decode payload rows, skipping the one written by a version we cannot read.

    An unreadable row is a warning, never a startup failure: the queue must still come up
    with the rows it does understand, in the order the query asked for.
    """
    jobs: list[Job] = []
    for row in rows:
        try:
            jobs.append(row_to_job(row))
        except (KeyError, TypeError, ValueError) as exc:
            log.warning("skipping an unreadable jobs row: %s", exc)
    return tuple(jobs)
