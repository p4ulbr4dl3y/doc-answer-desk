"""Health, identity and pipeline-description routes."""

from __future__ import annotations

from contextlib import suppress

from litestar import Request, Response, get
from litestar.datastructures import State
from litestar.di import NamedDependency
from ocrrag_services import PipelineInfo, Principal

from ..keys import KeyNotFound
from ..schemas import MeResponse as MeResponseModel


@get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. Deliberately touches no plugin."""
    return {"status": "ok"}


@get("/readyz")
async def readyz(state: State) -> Response[dict[str, str]]:
    """Readiness: probe-friendly 503 until the pipeline is built, then the namespace."""
    service = getattr(state, "service", None)
    if service is None:
        return Response({"status": "not_ready"}, status_code=503)
    return Response({"status": "ready", "namespace": service.namespace})


@get("/info")
async def info(state: State) -> PipelineInfo:
    """Pipeline identity, the HTTP counterpart of `ocrrag doctor`."""
    return state.service.describe()


@get("/me")
async def me(
    request: Request, principal: NamedDependency[Principal], state: State
) -> MeResponseModel:
    """Who may do what, so a client hides actions its token cannot exercise.

    A UI that draws the Search button and then eats a 403 is showing a permission model
    it was never told about; one call fixes that without a second round trip per screen.
    """
    name: str | None = None
    key_id: str | None = getattr(request.state, "key_id", None)
    if key_id is not None:
        with suppress(KeyNotFound):
            name = state.keyring.get(key_id).name
    return MeResponseModel(kind=principal.kind, scopes=tuple(sorted(principal.scopes)), name=name)
