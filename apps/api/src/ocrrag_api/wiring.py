"""Which handlers answer under which prefix and tag, and the alias that still works.

One table, three spellings (ADR-0071): the canonical `/v1` router, the deprecated pre-version
alias of the same handler, and the root probes that never version. Building them from a
single table is what makes an alias impossible to forget: a route added to a group is served
under both names the moment it is registered, and `include_in_schema=False` keeps the
document describing one name only.
"""

from __future__ import annotations

from typing import Final

from litestar import Router
from litestar.handlers.http_handlers import HTTPRouteHandler
from litestar.openapi.spec import SecurityRequirement

from .openapi import BEARER
from .routes.ask import ask, ask_stream, attach_turn, stop_turn
from .routes.audit import read_audit
from .routes.auth import csrf, logout, refresh
from .routes.documents import (
    batch_documents,
    delete_document,
    document_chunks,
    documents,
    reindex_document,
    reread_document,
    update_document_meta,
    upload_document,
    upload_documents,
)
from .routes.error_reports import delete_error_report, list_error_reports, submit_error_report
from .routes.feedback import feedback_availability, list_feedback, put_feedback
from .routes.health import healthz, info, me, readyz
from .routes.job_units import rename_job_unit, retry_job_unit, skip_job_unit
from .routes.jobs import cancel_job, ingest, job_status, jobs, jobs_stream, retry_job
from .routes.keys import (
    create_key,
    get_key,
    key_audit,
    list_keys,
    revoke_key,
    rotate_key,
    update_key,
)
from .routes.pages import (
    delete_page_layout,
    document_find,
    document_page_image,
    document_pages,
    document_raw,
    document_review,
    page_layout,
    put_page_layout,
    recognize_region,
    reread_page,
)
from .routes.quality_tickets import (
    create_quality_ticket,
    export_quality_tickets_sft,
    get_quality_ticket,
    get_quality_ticket_dialogue,
    list_quality_tickets,
    resolve_quality_ticket,
)
from .routes.search import search
from .routes.sessions import (
    delete_recorded_session,
    list_recorded_sessions,
    recorded_session,
    rename_recorded_session,
)
from .routes.sources import scan_sources, sources
from .versioning import API_PREFIX

# A tag, the handlers it groups and the security they share.
RouteGroup = tuple[str, tuple[HTTPRouteHandler, ...], list[SecurityRequirement] | None]

ROUTE_GROUPS: Final[tuple[RouteGroup, ...]] = (
    ("health", (healthz, readyz, info), None),
    ("auth", (csrf, refresh, logout), None),
    ("access", (me,), BEARER),
    (
        "feedback",
        (
            feedback_availability,
            list_feedback,
            put_feedback,
            submit_error_report,
            list_error_reports,
            delete_error_report,
            list_quality_tickets,
            create_quality_ticket,
            export_quality_tickets_sft,
            get_quality_ticket,
            get_quality_ticket_dialogue,
            resolve_quality_ticket,
        ),
        BEARER,
    ),
    (
        "keys",
        (list_keys, get_key, create_key, update_key, rotate_key, revoke_key, key_audit),
        BEARER,
    ),
    ("audit", (read_audit,), BEARER),
    (
        "documents",
        (
            documents,
            upload_document,
            upload_documents,
            batch_documents,
            update_document_meta,
            delete_document,
            document_chunks,
            reindex_document,
            reread_document,
        ),
        BEARER,
    ),
    (
        "pages",
        (
            document_pages,
            document_find,
            document_review,
            page_layout,
            put_page_layout,
            delete_page_layout,
            recognize_region,
            reread_page,
            document_page_image,
            document_raw,
        ),
        BEARER,
    ),
    ("sources", (sources, scan_sources), BEARER),
    ("ask", (ask, ask_stream, attach_turn, stop_turn), BEARER),
    ("search", (search,), BEARER),
    (
        "jobs",
        (
            ingest,
            jobs,
            jobs_stream,
            job_status,
            cancel_job,
            retry_job,
            skip_job_unit,
            rename_job_unit,
            retry_job_unit,
        ),
        BEARER,
    ),
    (
        "sessions",
        (
            list_recorded_sessions,
            recorded_session,
            rename_recorded_session,
            delete_recorded_session,
        ),
        BEARER,
    ),
)


def routers() -> tuple[Router, ...]:
    """Canonical, deprecated and permanent spellings of the same handlers (ADR-0071).

    The `/v1` group is the only one the schema describes, so a client generated from the
    document never learns a deprecated name. The alias group answers the pre-version paths
    with `Deprecation`/`Sunset` headers and disappears at `SUNSET_AT`; probes answer at the
    root forever, because a probe is a contract with the platform, not with a client.
    """
    canonical = [
        Router(path=API_PREFIX, route_handlers=list(handlers), tags=[tag], security=security)
        for tag, handlers, security in ROUTE_GROUPS
    ]
    aliases = [
        Router(
            path="",
            route_handlers=list(handlers),
            tags=[tag],
            security=security,
            include_in_schema=False,
        )
        for tag, handlers, security in ROUTE_GROUPS
        if tag != "health"
    ]
    probes = Router(
        path="",
        route_handlers=[healthz, readyz, info],
        tags=["health"],
        include_in_schema=False,
    )
    return (*canonical, *aliases, probes)


__all__ = ["ROUTE_GROUPS", "RouteGroup", "routers"]
