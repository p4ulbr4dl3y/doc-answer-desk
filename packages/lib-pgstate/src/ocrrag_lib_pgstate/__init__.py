"""One shared way to reach Postgres for the application-state backends.

Two things live here, because they are the same decision in two shapes: `probe` is how a
backend proves its schema at startup (sync, fail-closed, bounded), and `dsn_policy` is
what an operator must not deploy (a password the repository prints). HTTP, storage and
business invariants are elsewhere; this package holds only what the four state backends
share.
"""

from __future__ import annotations

from .dsn_policy import assert_databases_are_not_public_secrets
from .probe import CONNECT_TIMEOUT, sync_probe

__all__ = [
    "CONNECT_TIMEOUT",
    "assert_databases_are_not_public_secrets",
    "sync_probe",
]
