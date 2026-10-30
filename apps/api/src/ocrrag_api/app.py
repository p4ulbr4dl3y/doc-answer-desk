"""HTTP adapter: Litestar routes over `ocrrag-services` (ADR-0018).

The app owns HTTP concerns only: DTOs, status codes, error mapping and the in-process job
queue. Pipeline construction, ingest and sessions stay use cases; `Pipeline` and plugins
never appear here (ARCH018).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from litestar import Litestar, Request, Response, get, post
from litestar.datastructures import State
from litestar.exceptions import NotFoundException
from litestar.params import FromPath, JSONBody
from ocrrag_core import (
    ConfigError,
    OcrRagError,
    PermanentError,
    Registry,
    StoreFilter,
    TransientError,
)
from ocrrag_services import (
    DEFAULT_SESSIONS_ROOT,
    ChatService,
    PipelineInfo,
    PipelineService,
    list_sessions,
)

from .jobs import JobRegistry
from .schemas import AskRequest, AskResponse, IngestAccepted, JobStatus, SessionsResponse


def create_app(
    *,
    spec_path: str | Path,
    sessions_root: str | Path = DEFAULT_SESSIONS_ROOT,
    registry: Registry | None = None,
) -> Litestar:
    """Build the ASGI app; `registry` is a test seam, production resolves entry points."""

    @asynccontextmanager
    async def lifespan(app: Litestar) -> AsyncIterator[None]:
        service = await PipelineService.open(spec_path, registry=registry)
        try:
            async with anyio.create_task_group() as tasks:
                app.state.service = service
                app.state.chat = ChatService.attach(service, sessions_root)
                app.state.sessions_root = Path(sessions_root)
                app.state.jobs = JobRegistry(service, tasks)
                yield
                tasks.cancel_scope.cancel()
        finally:
            await service.aclose()

    return Litestar(
        route_handlers=[
            healthz,
            readyz,
            info,
            ask,
            ingest,
            job_status,
            list_recorded_sessions,
        ],
        lifespan=[lifespan],
        exception_handlers={
            OcrRagError: _ocrrag_error,
            NotFoundException: _not_found,
        },
    )


# --- routes -----------------------------------------------------------------


@get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. Deliberately touches no plugin."""
    return {"status": "ok"}


@get("/readyz")
async def readyz(state: State) -> dict[str, str]:
    """Readiness: the pipeline was built and its plugins are open."""
    if getattr(state, "service", None) is None:
        raise ConfigError("pipeline is not ready")
    return {"status": "ready", "namespace": state.service.namespace}


@get("/info")
async def info(state: State) -> PipelineInfo:
    """Pipeline identity, the HTTP counterpart of `ocrrag doctor`."""
    return state.service.describe()


@post("/ask")
async def ask(data: JSONBody[AskRequest], state: State) -> AskResponse:
    flt = StoreFilter(document_ids=data.document_ids) if data.document_ids else None
    if data.session:
        answer = await state.chat.ask(data.session, data.query, flt=flt)
    else:
        answer = await state.service.ask(data.query, flt=flt)
    return AskResponse(namespace=state.service.namespace, answer=answer, session=data.session)


@post("/ingest", status_code=202)
async def ingest(state: State) -> IngestAccepted:
    """Queue a corpus ingest; poll `/jobs/{id}` for progress."""
    job = state.jobs.submit()
    return IngestAccepted(job_id=job.id, state=job.state.value)


@get("/jobs/{job_id:str}")
async def job_status(job_id: FromPath[str], state: State) -> JobStatus:
    job = state.jobs.get(job_id)
    if job is None:
        raise NotFoundException(detail=f"unknown job {job_id!r}")
    return JobStatus(
        job_id=job.id,
        state=job.state.value,
        total=job.total,
        processed=job.processed,
        error=job.error,
    )


@get("/sessions")
async def list_recorded_sessions(state: State) -> SessionsResponse:
    return SessionsResponse(sessions=await list_sessions(state.sessions_root))


# --- error mapping ----------------------------------------------------------


def _status_for(exc: OcrRagError) -> int:
    if isinstance(exc, ConfigError):
        return 400
    if isinstance(exc, TransientError):
        return 503
    if isinstance(exc, PermanentError):
        return 422
    return 500


def _ocrrag_error(request: Request, exc: OcrRagError) -> Response[dict[str, object]]:
    return Response(
        {"error": {"code": type(exc).__name__, "message": str(exc)}},
        status_code=_status_for(exc),
    )


def _not_found(request: Request, exc: NotFoundException) -> Response[dict[str, object]]:
    return Response(
        {"error": {"code": "NotFound", "message": exc.detail}},
        status_code=404,
    )


__all__ = ["create_app"]
