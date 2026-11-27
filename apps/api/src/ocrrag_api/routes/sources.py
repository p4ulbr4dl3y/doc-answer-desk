"""Connector source routes: what can be ingested and how the index differs from it."""

from __future__ import annotations

from litestar import get, post
from litestar.datastructures import State
from litestar.di import NamedDependency
from ocrrag_services import Principal, ScanReport

from ..openapi import SOURCE_ERRORS
from ..schemas import SourcesResponse


@get("/sources", responses=SOURCE_ERRORS)
async def sources(principal: NamedDependency[Principal], state: State) -> SourcesResponse:
    """What the connector can ingest right now.

    Without this a client can only say "ingest everything": paths are a server-side
    detail and connector uris are the connector's own namespace (ADR-0025).
    """
    view = await state.service.sources(principal)
    return SourcesResponse(
        namespace=state.service.namespace,
        sources=view.sources,
        connector=view.connector,
        location=view.location,
    )


@post("/sources/scan", status_code=200, responses=SOURCE_ERRORS)
async def scan_sources(principal: NamedDependency[Principal], state: State) -> ScanReport:
    """Compare the connector with the index: added, changed, unchanged, missing.

    A read-only diff. Fetching and hashing happen here; nothing is indexed until the
    client submits the uris it wants through `POST /ingest` (ADR-0033).
    """
    return await state.service.scan_sources(principal)
