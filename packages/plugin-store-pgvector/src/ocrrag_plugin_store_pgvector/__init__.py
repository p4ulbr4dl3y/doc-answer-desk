"""pgvector store plugin: one object implements both `Store` and `LexicalIndex`."""

from __future__ import annotations

from .settings import LOCAL_DSN, PgVectorSettings
from .store import PgVectorStore

__all__ = ["LOCAL_DSN", "PgVectorSettings", "PgVectorStore"]
