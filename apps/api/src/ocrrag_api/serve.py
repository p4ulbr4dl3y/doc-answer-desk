"""Run the app under uvicorn on an event loop its Postgres drivers can use."""

from __future__ import annotations

import asyncio
from typing import Any

import uvicorn
from ocrrag_lib_pgstate import loop_factory


def serve(app: Any, **config: Any) -> None:
    """`uvicorn.run`, except that Windows gets a selector loop (see `ocrrag_lib_pgstate.loop`).

    uvicorn picks `ProactorEventLoop` on Windows by itself, which async psycopg cannot use;
    the server is then driven on a runner that owns the right loop. Everywhere else this is
    `uvicorn.run` unchanged.
    """
    factory = loop_factory()
    if factory is None:
        uvicorn.run(app, **config)
        return
    server = uvicorn.Server(uvicorn.Config(app, **config))
    with asyncio.Runner(loop_factory=factory) as runner:
        runner.run(server.serve())


__all__ = ["serve"]
