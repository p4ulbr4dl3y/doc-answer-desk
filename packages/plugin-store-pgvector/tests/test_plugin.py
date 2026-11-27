"""Plugin packaging: entry points, port identity, config validation. No database needed."""

from __future__ import annotations

import pytest
from ocrrag_core.ports import LexicalIndex, Store
from ocrrag_core.registry import Registry
from ocrrag_plugin_store_pgvector.mapping import hit
from ocrrag_plugin_store_pgvector.settings import PgVectorSettings
from pydantic import ValidationError

# The knobs a spec must state; a unit test is not a deployment and picks the measured ones.
QUALITY_KNOBS = {"hnsw_ef_search": 40, "bm25_k1": 1.2, "bm25_b": 0.75}


def test_the_store_is_also_the_lexical_capability() -> None:
    """`lexical` is not composed on its own: the store that owns the chunks implements it."""
    registry = Registry()
    assert registry.load() >= 1, "plugin declares no entry points"
    assert "pgvector" in registry.names("store")
    assert "pgvector" not in registry.names("lexical"), "lexical must not be a separate stage"

    store = registry.create("store", "pgvector")
    assert isinstance(store, Store)
    assert isinstance(store, LexicalIndex)
    assert store.protocol_version == "store@10"
    assert store.settings_model is PgVectorSettings
    assert store.capabilities.incremental
    assert store.capabilities.extra["analyzer"] == "russian"


def test_a_hit_carries_the_document_uri_not_the_store_name() -> None:
    """`source` is what a citation opens, not which plugin produced the row."""
    row = (
        "chunk-1",
        "doc-1",
        "текст",
        0,
        0,
        0,
        (),
        {},
        0.5,
        "s3://corpus/scan.pdf",
    )
    assert hit(row, "cosine").source == "s3://corpus/scan.pdf"


def test_store_dsn_is_overridden_by_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pipeline spec is non-secret; the store role credential stays in env."""
    monkeypatch.setenv("OCRAG_STORE_DSN", "postgresql://ocrrag_store:secret@db:5432/ocrrag")
    settings = PgVectorSettings.model_validate(
        {
            "dsn": "postgresql://bootstrap:secret@db/ocrrag",
            "dim": 8,
            "hnsw_ef_search": 40,
            "bm25_k1": 1.2,
            "bm25_b": 0.75,
        }
    )
    assert settings.dsn == "postgresql://ocrrag_store:secret@db:5432/ocrrag"


def test_settings_require_dim_and_a_safe_table_name() -> None:
    with pytest.raises(ValidationError):
        PgVectorSettings()
    with pytest.raises(ValidationError, match="table"):
        PgVectorSettings(dim=8, table="chunks; DROP TABLE chunks", **QUALITY_KNOBS)

    settings = PgVectorSettings(dim=8, **QUALITY_KNOBS)
    assert settings.table == "chunks"
    assert settings.pool_size == 5
    assert settings.hnsw_ef_search == 40


def test_quality_knobs_are_required_and_named() -> None:
    """Each of these moves recall or precision: the spec states it, the plugin does not guess."""
    with pytest.raises(ValidationError, match="hnsw_ef_search is required"):
        PgVectorSettings(dim=8, bm25_k1=1.2, bm25_b=0.75)
    with pytest.raises(ValidationError, match="bm25_k1 is required"):
        PgVectorSettings(dim=8, hnsw_ef_search=40, bm25_b=0.75)
    with pytest.raises(ValidationError, match="bm25_b is required"):
        PgVectorSettings(dim=8, hnsw_ef_search=40, bm25_k1=1.2)
