"""Connection-level guardrails shared by the PostgreSQL adapters.

These are libpq ``options`` passed to each pool connection, not server-wide settings:
one backend cannot silently remove another backend's query or lock timeout.
"""

from typing import Final

# Keep requests bounded, fail quickly on a contested lock, and retire transactions left
# idle by a broken client. The values are in milliseconds, as PostgreSQL expects.
PG_CONNECTION_OPTIONS: Final[str] = (
    "-c statement_timeout=120000 "
    "-c lock_timeout=5000 "
    "-c idle_in_transaction_session_timeout=60000"
)

__all__ = ["PG_CONNECTION_OPTIONS"]
