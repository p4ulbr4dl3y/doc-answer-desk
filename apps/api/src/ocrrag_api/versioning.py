"""Where the API lives, and the window the old spelling still has (ADR-0071).

`/v1` is the canonical prefix. The unversioned spelling keeps working for one window so a
client written before the move does not break on the day of the release, but every such
answer says when it stops: `Deprecation` and `Sunset` are the contract, and a changelog
entry is not.

The two dates below are constants, not configuration. A sunset that can move without a
release is not a promise; moving it is a code change with a diff, a test and a reviewer.
"""

from __future__ import annotations

from datetime import UTC, datetime
from email.utils import format_datetime
from typing import Final

API_PREFIX: Final[str] = "/v1"

# RFC 9745 `Deprecation` wants a structured timestamp; RFC 8594 `Sunset` wants an HTTP date.
DEPRECATED_AT: Final[datetime] = datetime(2026, 11, 7, tzinfo=UTC)
SUNSET_AT: Final[datetime] = datetime(2027, 11, 7, tzinfo=UTC)


def canonical_path(path: str) -> str:
    """The versioned spelling of an API path."""
    return f"{API_PREFIX}{path}"


def is_versioned(path: str) -> bool:
    """Whether a path already names the version; `/v1` itself counts."""
    return path == API_PREFIX or path.startswith(f"{API_PREFIX}/")


def unversioned_path(path: str) -> str:
    """The shape the routers, the limiter and the usage buckets reason about."""
    return path[len(API_PREFIX) :] if is_versioned(path) else path


def deprecation_headers(legacy_path: str) -> dict[str, str]:
    """What a deprecated alias promises: since when, until when, and where it moved.

    `Link` with `rel="successor-version"` names the replacement, so a client that logs the
    header can follow it without reading a migration guide.
    """
    return {
        "Deprecation": f"@{int(DEPRECATED_AT.timestamp())}",
        "Sunset": format_datetime(SUNSET_AT, usegmt=True),
        "Link": f'<{canonical_path(legacy_path)}>; rel="successor-version"',
    }


__all__ = [
    "API_PREFIX",
    "DEPRECATED_AT",
    "SUNSET_AT",
    "canonical_path",
    "deprecation_headers",
    "is_versioned",
    "unversioned_path",
]
