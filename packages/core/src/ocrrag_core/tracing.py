"""Tracing seam: a protocol with a no-op default, so core stays dependency-free.

An OpenTelemetry adapter lives in `apps/`, never here.
"""

from __future__ import annotations

from collections.abc import Generator, Mapping
from contextlib import AbstractContextManager, contextmanager
from typing import Protocol, runtime_checkable

type TraceValue = str | int | float | bool


@runtime_checkable
class Tracer(Protocol):
    def span(self, name: str, attrs: Mapping[str, TraceValue]) -> AbstractContextManager[None]:
        """Return a context manager. Implementations must never raise on attribute values."""
        ...


class NullTracer:
    @contextmanager
    def span(self, name: str, attrs: Mapping[str, TraceValue]) -> Generator[None, None, None]:
        del name, attrs
        yield


NULL_TRACER = NullTracer()
