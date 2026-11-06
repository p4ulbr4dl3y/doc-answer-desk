"""Where the run's files are: one resolution rule, one place to explain it.

`--spec` wins, then `OCRAG_SPEC`, then `./configs/pipeline/default.yaml`. Without any of
them the command fails with the paths it tried instead of a bare `FileNotFoundError`:
"where is your pipeline" is the first question a terminal tool has to answer, and
answering it in every command's `--help` is not the same as answering it once.

The same rule covers the journal root, so `ocrrag sessions` and `ocrrag ask --session`
cannot disagree about which dialogues exist. `doctor` prints every resolved path, which is
also why a relative default is safe: the answer is visible instead of implied.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from ocrrag_core import ConfigError, Registry
from ocrrag_services import (
    DEFAULT_PAGE_CACHE_ROOT,
    DEFAULT_SESSIONS_ROOT,
    DEFAULT_UPLOADS_ROOT,
    ChatService,
    PipelineService,
)

from .console import Console

SPEC_ENV: Final = "OCRAG_SPEC"
SESSIONS_ENV: Final = "OCRAG_SESSIONS"
DEFAULT_SPEC: Final = Path("configs/pipeline/default.yaml")


@dataclass(frozen=True)
class Settings:
    """Resolved inputs for one invocation, with the provenance of each."""

    spec: Path | None
    spec_source: str
    sessions: Path
    sessions_source: str

    def require_spec(self) -> Path:
        """The spec, or an error that lists what was tried."""
        if self.spec is not None:
            return self.spec
        raise ConfigError(
            "no pipeline spec: pass --spec PATH, set "
            f"{SPEC_ENV}, or create {DEFAULT_SPEC.as_posix()} "
            "(nothing was found in any of them)"
        )

    @property
    def data_roots(self) -> tuple[tuple[str, Path], ...]:
        """Every on-disk root this process may touch, for `doctor`."""
        return (
            ("sessions", self.sessions),
            ("uploads", DEFAULT_UPLOADS_ROOT),
            ("pages", DEFAULT_PAGE_CACHE_ROOT),
        )


@dataclass(frozen=True)
class Context:
    """What every command gets: resolved settings, the console and the test seam."""

    settings: Settings
    console: Console
    registry: Registry | None = None


def resolve(spec: Path | None, sessions: Path | None) -> Settings:
    """Apply the precedence rule once, recording where each value came from."""
    chosen_spec, spec_source = _pick(
        spec, SPEC_ENV, "--spec", DEFAULT_SPEC, default_must_exist=True
    )
    chosen_sessions, sessions_source = _pick(
        sessions, SESSIONS_ENV, "--sessions", DEFAULT_SESSIONS_ROOT, default_must_exist=False
    )
    return Settings(
        spec=chosen_spec,
        spec_source=spec_source,
        sessions=chosen_sessions or DEFAULT_SESSIONS_ROOT,
        sessions_source=sessions_source,
    )


def _pick(
    value: Path | None,
    env: str,
    flag: str,
    default: Path,
    *,
    default_must_exist: bool,
) -> tuple[Path | None, str]:
    if value is not None:
        return value.expanduser(), flag
    configured = os.environ.get(env, "").strip()
    if configured:
        return Path(configured).expanduser(), env
    if default_must_exist and not default.exists():
        return None, "missing"
    return default, "default"


@asynccontextmanager
async def pipeline(ctx: Context) -> AsyncIterator[PipelineService]:
    """One built pipeline for the duration of a command; always closed."""
    service = await PipelineService.open(ctx.settings.require_spec(), registry=ctx.registry)
    try:
        yield service
    finally:
        await service.aclose()


@asynccontextmanager
async def chat(ctx: Context) -> AsyncIterator[ChatService]:
    """One pipeline plus the journal root: the pair `ask --session` needs."""
    async with pipeline(ctx) as service:
        yield ChatService.attach(service, ctx.settings.sessions)


__all__ = [
    "DEFAULT_SPEC",
    "SESSIONS_ENV",
    "SPEC_ENV",
    "Context",
    "Settings",
    "chat",
    "pipeline",
    "resolve",
]
