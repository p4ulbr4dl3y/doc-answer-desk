"""The event loop psycopg can run on, on every platform.

psycopg's async connections need a selector loop. On Windows Python - and uvicorn, which
asks for it by name - starts a `ProactorEventLoop`, and every pgvector, session or blob
call failed with «pool initialization incomplete» before the first query: the API, the CLI
and the evaluation harness could not talk to Postgres on a Windows workstation at all.
Elsewhere the default loop already is a selector loop, so nothing changes there.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from typing import Any


def loop_factory() -> Callable[[], asyncio.AbstractEventLoop] | None:
    """`SelectorEventLoop` on Windows, `None` (the runtime's default) everywhere else."""
    return asyncio.SelectorEventLoop if sys.platform == "win32" else None


def anyio_backend_options() -> dict[str, Any]:
    """`backend_options` for `anyio.run` and a Litestar `TestClient`."""
    factory = loop_factory()
    return {"loop_factory": factory} if factory is not None else {}


__all__ = ["anyio_backend_options", "loop_factory"]
