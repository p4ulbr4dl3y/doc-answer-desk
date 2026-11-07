"""Shared PostgreSQL connection guardrails stay connection-local and explicit."""

from __future__ import annotations

from ocrrag_core.postgres import PG_CONNECTION_OPTIONS


def test_pool_connections_have_statement_lock_and_idle_transaction_timeouts() -> None:
    assert "-c statement_timeout=120000" in PG_CONNECTION_OPTIONS
    assert "-c lock_timeout=5000" in PG_CONNECTION_OPTIONS
    assert "-c idle_in_transaction_session_timeout=60000" in PG_CONNECTION_OPTIONS
