"""Per-principal rate limiting at the HTTP boundary (security audit F-13).

The limiter lives in the memory of one process. With several replicas each keeps its own
buckets, so the cluster-wide ceiling is up to `replicas x budget`; that is a decision,
not an oversight (ADR-0073 §7: a shared counter is a transaction per request, and the
hard global limit belongs to the proxy's `limit_req`). A bucket is keyed by
``(subject, route class)``; the subject comes from the verified principal, never from a
header. The one exception is the ``auth`` class: a failed authentication has no verified
principal yet, so its bucket is keyed by the client address (``public_client_ip``) and
exists to make guessing tokens expensive (ADR-0074 §5). The public sign-in routes
(``POST /auth/refresh``, ``POST /auth/logout``) are charged to the same bucket on every
call, failed or not: they are reachable without a token (ADR-0119 §2). Memory is bounded
twice: a full bucket carries no state and is swept once its refill would restore it, and
the map never grows past ``max_buckets`` (the least recently used bucket is dropped first).

The algorithm is a token bucket. It starts with one minute worth of requests and refills
continuously, so a client may burst up to its minute budget and then settles at the
sustained rate. A denied request does not consume a token, and ``Retry-After`` is the
time until the next whole token appears.
"""

from __future__ import annotations

import ipaddress
import math
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from ocrrag_core import ConfigError
from pydantic import BaseModel, ConfigDict, Field

ENV_PREFIX: Final = "OCRAG_RATE_LIMIT_"
MAX_BUCKETS_ENV: Final = f"{ENV_PREFIX}MAX_BUCKETS"
MINUTE_S: Final = 60.0
# Sweeping on every request would make a busy server O(buckets) per call. A bucket only
# becomes droppable after its full refill time, so one sweep per minute is enough.
SWEEP_INTERVAL_S: Final = 60.0
_DOCS_PREFIXES: Final[tuple[str, ...]] = ("/schema", "/docs", "/redoc")


class RouteClass(StrEnum):
    """What a route costs: a model call, an OCR queue entry, a read or an admin action."""

    ask = "ask"
    ingest = "ingest"
    read = "read"
    admin = "admin"
    # Not a route: a failed authentication, charged to the client address instead of a
    # principal, because there is no verified principal yet (ADR-0074 §5).
    auth = "auth"


class RateLimitSettings(BaseModel):
    """Per-class budgets in requests per minute; ``0`` turns a class off.

    The bucket capacity equals the minute budget: a fresh client may burst up to it and
    then continues at the sustained rate. ``mode="off"`` is loopback-only, so the app
    keeps it unlimited unless limits are passed explicitly.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    ask_per_minute: int = Field(default=30, ge=0)
    ingest_per_minute: int = Field(default=10, ge=0)
    read_per_minute: int = Field(default=300, ge=0)
    admin_per_minute: int = Field(default=20, ge=0)
    # Failed authentications per minute per client address. Smaller than every other
    # budget on purpose: a person mistypes a token once, a script guessing them does not
    # stop (ADR-0074 §5). Zero turns the control off.
    auth_per_minute: int = Field(default=10, ge=0)
    max_buckets: int = Field(default=4096, ge=1)

    @classmethod
    def disabled(cls) -> RateLimitSettings:
        """Every class off: tests and local development do not pay for buckets."""
        return cls(
            ask_per_minute=0,
            ingest_per_minute=0,
            read_per_minute=0,
            admin_per_minute=0,
            auth_per_minute=0,
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> RateLimitSettings:
        """Read ``OCRAG_RATE_LIMIT_<CLASS>`` overrides, leaving other defaults intact."""
        values = os.environ if env is None else env
        overrides: dict[str, int] = {}
        for route in RouteClass:
            name = f"{ENV_PREFIX}{route.value.upper()}"
            raw = values.get(name)
            if raw is not None:
                overrides[f"{route.value}_per_minute"] = _integer(name, raw, minimum=0)
        raw_max = values.get(MAX_BUCKETS_ENV)
        if raw_max is not None:
            overrides["max_buckets"] = _integer(MAX_BUCKETS_ENV, raw_max, minimum=1)
        return cls(**overrides)

    def rate_for(self, route: RouteClass) -> int:
        """Requests per minute for one class; the field name follows the enum value."""
        return int(getattr(self, f"{route.value}_per_minute"))


def route_class(method: str, path: str) -> RouteClass:
    """Classify a route by what it does, not by which handler happens to serve it.

    ``/ask`` and ``/ask/stream`` share one budget because they are the same turn on two
    transports. Mutations that feed the OCR queue are ``ingest``; key management is
    ``admin``; everything else (lists, search, sessions, job polling) is ``read``.
    """
    if path in {"/ask", "/ask/stream"}:
        return RouteClass.ask
    if path == "/keys" or path.startswith("/keys/"):
        return RouteClass.admin
    if _is_write(method, path):
        return RouteClass.ingest
    return RouteClass.read


def is_docs_path(path: str) -> bool:
    """Documentation and schema endpoints are infrastructure, not work to charge."""
    return path == "/openapi.json" or any(
        path == prefix or path.startswith(f"{prefix}/") for prefix in _DOCS_PREFIXES
    )


def _is_write(method: str, path: str) -> bool:
    if method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return False
    if path in {"/ingest", "/sources/scan", "/documents", "/quality-tickets"}:
        return True
    if path.startswith("/documents/"):
        return True
    if path.startswith("/quality-tickets/") and path.endswith("/resolve"):
        return True
    return path.startswith("/jobs/") and path.endswith(("/cancel", "/retry"))


def _integer(name: str, raw: str, *, minimum: int) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise ConfigError(f"{name} must be at least {minimum}, got {value}")
    return value


@dataclass
class _Bucket:
    tokens: float
    updated_at: float
    capacity: float
    rate_per_second: float

    def refill(self, now: float) -> None:
        elapsed = max(0.0, now - self.updated_at)
        self.tokens = min(self.capacity, self.tokens + elapsed * self.rate_per_second)
        self.updated_at = now

    def is_full(self, now: float) -> bool:
        return self.tokens + max(0.0, now - self.updated_at) * self.rate_per_second >= (
            self.capacity
        )


class RateLimiter:
    """Token buckets keyed by ``(subject, route class)``, with a bounded map.

    ``clock`` is a test seam: production uses ``time.monotonic``, tests move time
    forward without sleeping. The limiter is synchronous and runs on the event loop;
    ``before_request`` never awaits inside it, so one request cannot interleave another.
    """

    def __init__(
        self,
        settings: RateLimitSettings,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._settings = settings
        self._clock = clock or time.monotonic
        self._buckets: dict[tuple[str, RouteClass], _Bucket] = {}
        self._last_sweep = self._clock()

    @property
    def bucket_count(self) -> int:
        """Live buckets: the memory bound is part of the contract, not an accident."""
        return len(self._buckets)

    def check(self, subject: str, route: RouteClass) -> int | None:
        """Charge one request; return ``Retry-After`` seconds when the budget is spent."""
        rate = self._settings.rate_for(route)
        if rate <= 0:
            return None
        now = self._clock()
        self._sweep(now)
        key = (subject, route)
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = _Bucket(
                tokens=float(rate),
                updated_at=now,
                capacity=float(rate),
                rate_per_second=rate / MINUTE_S,
            )
            self._make_room()
            self._buckets[key] = bucket
        else:
            bucket.refill(now)
        if bucket.tokens >= 1.0:
            bucket.tokens -= 1.0
            return None
        wait = (1.0 - bucket.tokens) / bucket.rate_per_second
        return max(1, math.ceil(wait))

    def _sweep(self, now: float) -> None:
        if (
            now - self._last_sweep < SWEEP_INTERVAL_S
            and len(self._buckets) < self._settings.max_buckets
        ):
            return
        stale = [key for key, bucket in self._buckets.items() if bucket.is_full(now)]
        for key in stale:
            del self._buckets[key]
        self._last_sweep = now

    def _make_room(self) -> None:
        while len(self._buckets) >= self._settings.max_buckets:
            oldest = min(self._buckets, key=lambda key: self._buckets[key].updated_at)
            del self._buckets[oldest]


def public_client_ip(peer: tuple[str, int] | None, forwarded_for: str | None = None) -> str | None:
    """Return the client address already normalized by ``edge.py``, or ``None`` locally.

    The edge middleware resolves trusted proxy chains before the request guard runs. This
    helper therefore uses only the ASGI socket peer and deliberately ignores the optional
    legacy ``forwarded_for`` argument: consulting it again would re-open the trust decision.
    Loopback is a local CLI/probe, not a client to throttle; other private addresses are
    valid callers too and receive their own bounded auth bucket.
    """
    if peer is None:
        return None
    try:
        address = ipaddress.ip_address(peer[0])
    except ValueError:
        return None
    if address.is_loopback or address.is_unspecified:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return str(address)


__all__ = [
    "ENV_PREFIX",
    "MAX_BUCKETS_ENV",
    "RateLimitSettings",
    "RateLimiter",
    "RouteClass",
    "is_docs_path",
    "public_client_ip",
    "route_class",
]
