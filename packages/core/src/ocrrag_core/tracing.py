"""Tracing seam: a protocol with a no-op default, so core stays dependency-free.

An OpenTelemetry adapter lives in `apps/`, never here.
"""

from __future__ import annotations

from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class Tracer(Protocol):
    def span(self, name: str, attrs: Mapping[str, Any]) -> Any:
        """Return a context manager. Implementations must never raise on attribute values."""
        ...


class NullTracer:
    @contextmanager
    def span(self, name: str, attrs: Mapping[str, Any]) -> Generator[None, None, None]:
        yield


NULL_TRACER = NullTracer()


@dataclass(frozen=True)
class SpanRecord:
    name: str
    attrs: Mapping[str, Any] = field(default_factory=dict[str, Any])
