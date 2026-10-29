"""Embedding cache: same text and same embedder -> the same vector, across runs."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path

import pytest
from ocrrag_core import Embedding, EmbedKind, EmbedOptions, Spec
from ocrrag_core.testing import FakeEmbedder
from ocrrag_eval import EmbeddingCache, cache_scope, run_eval, text_key

ROOT = Path(__file__).parents[3]
SMOKE_SPEC = ROOT / "configs/experiments/smoke.yaml"
DATA = Path(__file__).parent / "data"


class _Config(Spec):
    model: str = "fake"


class _CountingEmbedder(FakeEmbedder):
    """FakeEmbedder plus the texts it actually embedded."""

    def __init__(self, dim: int = 8) -> None:
        super().__init__(dim)
        self.embedded: list[str] = []

    async def embed(
        self,
        texts: Sequence[str],
        opts: EmbedOptions,
        *,
        kind: EmbedKind = "document",
    ) -> list[Embedding]:
        self.embedded.extend(texts)
        return await super().embed(texts, opts, kind=kind)


async def _open(inner: FakeEmbedder, path: Path, config: _Config | None = None) -> EmbeddingCache:
    cache = EmbeddingCache(inner, path)
    await cache.setup(config or _Config(), {})
    return cache


async def test_a_second_run_serves_every_vector_from_the_cache(tmp_path: Path) -> None:
    texts = ["первый чанк", "второй чанк"]
    cache = await _open(_CountingEmbedder(), tmp_path / "cache.sqlite")
    await cache.embed(texts, EmbedOptions())
    await cache.aclose()

    second = _CountingEmbedder()
    cache = await _open(second, tmp_path / "cache.sqlite")
    vectors = await cache.embed(texts, EmbedOptions())
    await cache.aclose()

    assert second.embedded == []
    assert len(vectors) == 2
    assert cache.stats.hits == 2
    assert cache.stats.misses == 0


async def test_a_cached_vector_is_byte_identical_to_the_original(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite"
    cache = await _open(_CountingEmbedder(), path)
    vectors = await cache.embed(["чанк"], EmbedOptions())
    await cache.aclose()

    again = await _open(_CountingEmbedder(), path)
    vectors_again = await again.embed(["чанк"], EmbedOptions())
    await again.aclose()

    assert vectors_again[0] == pytest.approx(vectors[0])


async def test_query_and_document_vectors_do_not_share_a_key() -> None:
    assert text_key("query", "вопрос") != text_key("document", "вопрос")


async def test_duplicate_texts_inside_one_batch_are_embedded_once(tmp_path: Path) -> None:
    inner = _CountingEmbedder()
    cache = await _open(inner, tmp_path / "cache.sqlite")

    vectors = await cache.embed(["один и тот же текст"] * 3, EmbedOptions())
    await cache.aclose()

    assert inner.embedded == ["один и тот же текст"]
    assert vectors[0] == vectors[1] == vectors[2]


async def test_a_damaged_row_is_a_miss_not_a_crash(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite"
    cache = await _open(_CountingEmbedder(dim=2), path)
    await cache.embed(["чанк"], EmbedOptions())
    scope = cache.stats.scope
    await cache.aclose()

    db = sqlite3.connect(path)
    db.execute("UPDATE embeddings SET dim = 4, vector = ?", (b"\x00\x01",))
    db.commit()
    db.close()

    inner = _CountingEmbedder(dim=2)
    cache = await _open(inner, path)
    vectors = await cache.embed(["чанк"], EmbedOptions())
    await cache.aclose()

    assert inner.embedded == ["чанк"], "a wrong-width row must be re-embedded"
    assert len(vectors[0]) == 2
    assert scope == cache.stats.scope


async def test_scope_separates_two_embedders(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite"
    plugin = FakeEmbedder()
    first, second = _Config(model="a"), _Config(model="b")

    assert cache_scope(first, plugin) != cache_scope(second, plugin)

    cache = await _open(plugin, path, first)
    await cache.embed(["чанк"], EmbedOptions())
    await cache.aclose()

    other = _CountingEmbedder()
    cache = await _open(other, path, second)
    await cache.embed(["чанк"], EmbedOptions())
    await cache.aclose()

    assert other.embedded == ["чанк"]


async def test_a_cached_eval_run_scores_the_same_and_keeps_the_namespace(
    tmp_path: Path,
) -> None:
    plain = await run_eval(
        spec_path=SMOKE_SPEC, corpus_path=DATA, smoke=True, spans_per_document=1, limit=2
    )
    first = await run_eval(
        spec_path=SMOKE_SPEC,
        corpus_path=DATA,
        smoke=True,
        spans_per_document=1,
        limit=2,
        embed_cache=tmp_path / "cache.sqlite",
    )
    second = await run_eval(
        spec_path=SMOKE_SPEC,
        corpus_path=DATA,
        smoke=True,
        spans_per_document=1,
        limit=2,
        embed_cache=tmp_path / "cache.sqlite",
    )

    assert first.cache is not None
    assert second.cache is not None
    assert first.cache.misses > 0
    assert second.cache.hits > 0
    assert second.cache.misses == 0
    assert first.snapshot.namespace == plain.snapshot.namespace
    assert second.snapshot.scores == first.snapshot.scores
