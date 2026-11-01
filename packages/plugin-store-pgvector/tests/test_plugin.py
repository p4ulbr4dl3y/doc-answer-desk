"""Plugin packaging: entry points, port identity, config validation. No database needed."""

from __future__ import annotations

import pytest
from ocrrag_core.ports import LexicalIndex, Store
from ocrrag_core.registry import Registry
from ocrrag_plugin_store_pgvector.settings import PgVectorSettings
from pydantic import ValidationError


def test_the_store_is_also_the_lexical_capability() -> None:
    """`lexical` is not composed on its own: the store that owns the chunks implements it."""
    registry = Registry()
    assert registry.load() >= 1, "plugin declares no entry points"
    assert "pgvector" in registry.names("store")
    assert "pgvector" not in registry.names("lexical"), "lexical must not be a separate stage"

    store = registry.create("store", "pgvector")
    assert isinstance(store, Store)
    assert isinstance(store, LexicalIndex)
    assert store.protocol_version == "store@7"
    assert store.settings_model is PgVectorSettings
    assert store.capabilities.incremental
    assert store.capabilities.extra["analyzer"] == "russian"


def test_settings_require_dim_and_a_safe_table_name() -> None:
    with pytest.raises(ValidationError):
        PgVectorSettings()
    with pytest.raises(ValidationError):
        PgVectorSettings(dim=8, table="chunks; DROP TABLE chunks")

    settings = PgVectorSettings(dim=8)
    assert settings.table == "chunks"
    assert settings.pool_size == 5
    assert settings.hnsw_ef_search == 40
