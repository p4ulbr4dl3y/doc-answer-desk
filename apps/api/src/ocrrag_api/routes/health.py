"""Health, identity and pipeline-description routes."""

from __future__ import annotations

import logging
import time
from contextlib import suppress
from typing import Final

import anyio
from litestar import Request, Response, get
from litestar.datastructures import State
from litestar.di import NamedDependency
from ocrrag_services import LOCAL_PRINCIPAL, PipelineInfo, Principal
from ocrrag_services.keys import KeyNotFound

from ..openapi import ME_ERRORS
from ..schemas import MeResponse as MeResponseModel

log = logging.getLogger(__name__)

# A probe that waits on a wedged store is a probe that hangs; past this the answer is 503.
READY_TIMEOUT_S: Final[float] = 2.0
# Readiness is polled every few seconds, and this route is unauthenticated: asking the
# store on every probe would let anyone use health checks as load.
READY_CACHE_S: Final[float] = 1.0
# A document id that cannot exist: a question the store answers without reading the corpus.
READY_PROBE_ID: Final[str] = "0" * 16


@get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. Deliberately touches no plugin."""
    return {"status": "ok"}


@get("/readyz")
async def readyz(state: State) -> Response[dict[str, object]]:
    """Readiness: 503 until the pipeline answers, not merely until it was built.

    A liveness probe that only checks the lifespan would keep a broken deployment in the
    load balancer: the store can be gone while the process is up. The probe asks the
    pipeline a question that cannot touch a real document and answers 503 if the question
    times out or raises. The answer is cached for a second so unauthenticated polling
    cannot turn health checks into load.
    """
    service = getattr(state, "service", None)
    if service is None:
        return _remember(state, 503, {"status": "not_ready", "reason": "pipeline"})
    cached: tuple[float, int, dict[str, object]] | None = getattr(state, "ready_result", None)
    if cached is not None and time.monotonic() - cached[0] < READY_CACHE_S:
        return Response(cached[2], status_code=cached[1])
    try:
        with anyio.fail_after(READY_TIMEOUT_S):
            await service.document_pages(LOCAL_PRINCIPAL, READY_PROBE_ID)
    except TimeoutError:
        log.warning("readiness: the pipeline did not answer in %ss", READY_TIMEOUT_S)
        return _remember(state, 503, {"status": "not_ready", "reason": "timeout"})
    except Exception:
        log.exception("readiness: the pipeline refused the probe")
        return _remember(state, 503, {"status": "not_ready", "reason": "pipeline"})
    # The probe answers `ready` and nothing else: it is unauthenticated, and the namespace
    # names the corpus, the embedding model and the index fingerprint (F-07). An operator
    # who wants the identity asks `/info` with a token.
    return _remember(state, 200, {"status": "ready"})


@get("/info")
async def info(state: State) -> PipelineInfo:
    """Pipeline identity, the HTTP counterpart of `ocrrag doctor`."""
    return state.service.describe()


@get("/me", responses=ME_ERRORS)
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
            name = (await state.keyring.get(key_id)).name
    return MeResponseModel(kind=principal.kind, scopes=tuple(sorted(principal.scopes)), name=name)


def _remember(state: State, status: int, payload: dict[str, object]) -> Response[dict[str, object]]:
    """Answer now and keep the answer for `READY_CACHE_S`."""
    state.ready_result = (time.monotonic(), status, payload)
    return Response(payload, status_code=status)
