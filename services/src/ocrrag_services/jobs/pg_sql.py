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

from .model import Job, JobDomain
from .pg_schema import row_to_job

log = logging.getLogger(__name__)

# One admission serializer per database: count-then-insert must not lose decisions
# between replicas (the last-admin rule used the same shape for keys).
_ADMIT_LOCK: Final[LiteralString] = "SELECT pg_advisory_xact_lock(hashtext('ocrrag:jobs:admit'))"
_PENDING: Final[LiteralString] = "state IN ('queued', 'running')"
# Which domain a row belongs to is a column since journal v6 (ADR-0122): the table keeps
# the answer beside the row, so listing one domain is an index lookup instead of a jsonb
# expression repeated in every statement. The column is generated from the payload, so it
# cannot drift from the document it describes.
_INGEST_ROWS: Final[LiteralString] = "domain = 'ingest'"
_TURN_ROWS: Final[LiteralString] = "domain = 'turn'"
# What peers asked for, as the row has it now; an absent key leaves the writer's value.
_KEEP_REQUESTS: Final[LiteralString] = (
    "jsonb_strip_nulls(jsonb_build_object("
    "'cancel_requested', CASE WHEN payload->>'cancel_requested' = 'true' THEN true END,"
    " 'skip_requested', payload->'skip_requested',"
    " 'title_requested', payload->'title_requested'))"
)


def domain_clause(domain: JobDomain | None) -> LiteralString:
    """The row predicate for one domain; no domain means both, so an empty fragment.

    A constant, not a parameter: the SQL text must stay a literal for psycopg, and the
    only values that can reach here are the two members of `JobDomain`.
    """
    if domain is JobDomain.ingest:
        return _INGEST_ROWS
    if domain is JobDomain.turn:
        return _TURN_ROWS
    return ""


def pending_count_sql(domain: JobDomain | None) -> LiteralString:
    """Count unfinished jobs cluster-wide, within one domain or (for reporting) both."""
    query = f"SELECT count(*) AS n FROM jobs WHERE {_PENDING}"
    clause = domain_clause(domain)
    return f"{query} AND {clause}" if clause else query


# Every asked turn whose ending was never written. Not "the newest `MAX_JOBS` rows": a
# dialogue turn is old news the moment the next document is queued, so one answer that
# never arrived must be found under a hundred newer jobs (I11, ADR-0120).
_UNSETTLED_TURNS: Final[LiteralString] = (
    "SELECT payload FROM jobs WHERE state = ANY(%s::text[]) AND "
    + _TURN_ROWS
    + " AND (payload->>'turn_question_seq')::integer > 0"
    " AND coalesce(payload->>'turn_closed', 'false') <> 'true'"
    " ORDER BY created_at, id"
)


def lane_domain(turns: bool | None) -> str | None:
    """The `domain` value a claim lane names, or `None` for "whichever row is older".

    The lane is a flag rather than the domain itself because the cluster has exactly two
    lanes (ADR-0119 §5); naming it `domain: JobDomain` is the change that waits for a
    third domain, not a behaviour.
    """
    if turns is None:
        return None
    return (JobDomain.turn if turns else JobDomain.ingest).value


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
