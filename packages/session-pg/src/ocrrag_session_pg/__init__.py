"""PostgreSQL-backed session journal. App-level data, not a core port or plugin (ADR-0073 §3)."""

from .log import PgSessionLog

__all__ = ["PgSessionLog"]
