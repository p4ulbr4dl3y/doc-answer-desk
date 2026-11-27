"""Rerank cache: the same `(query, chunk)` pair gets the same score, across runs."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from ocrrag_core import Capabilities, Chunk, Hit, RerankOptions, Spec
from ocrrag_core.ports import PluginDeps
from ocrrag_eval import RerankCache, pair_key, run_eval
from pydantic import BaseModel

DATA = Path(__file__).parent / "data"


class _Config(Spec):
    model: str = "fake-rerank"


class _CountingReranker:
    """Deterministic score from the pair; logs every text the model actually saw."""

    name = "fake"
    protocol_version = "reranker@2"
    settings_model: type[BaseModel] = _Config
    capabilities = Capabilities()

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        del config, deps

    async def aclose(self) -> None:
        return None

    async def rerank(self, query: str, hits: Sequence[Hit], opts: RerankOptions) -> list[Hit]:
        items = list(hits)
        self.calls.append((query, tuple(hit.chunk.text for hit in items)))
        scored = [(score(query, hit.chunk.text), index, hit) for index, hit in enumerate(items)]
        scored.sort(key=lambda entry: (-entry[0], entry[1]))
        return [
            hit.model_copy(update={"score": value, "score_kind": "rerank"})
            for value, _, hit in scored[: opts.top_n]
        ]


def score(query: str, text: str) -> float:
    return float(len(query) + len(text))


def _hit(chunk_id: str, text: str, *, score_value: float = 0.0, source: str = "doc.md") -> Hit:
    return Hit(
        chunk=Chunk(
            id=chunk_id,
            document_id="doc",
            text=text,
            order=0,
            page_from=0,
            page_to=0,
        ),
        score=score_value,
        score_kind="cosine",
        source=source,
    )


async def _open(inner: Any, path: Path, config: _Config | None = None) -> RerankCache:
    cache = RerankCache(inner, path)
    await cache.setup(config or _Config(), {})
    return cache


async def test_a_second_run_serves_every_score_from_the_cache(tmp_path: Path) -> None:
    hits = [_hit("c1", "первый чанк"), _hit("c2", "второй чанк")]
    cache = await _open(_CountingReranker(), tmp_path / "cache.sqlite")
    first = await cache.rerank("вопрос", hits, RerankOptions(top_n=2))
    await cache.aclose()

    second_inner = _CountingReranker()
    cache = await _open(second_inner, tmp_path / "cache.sqlite")
    second = await cache.rerank("вопрос", hits, RerankOptions(top_n=2))
    await cache.aclose()

    assert second_inner.calls == []
    assert [hit.chunk.id for hit in second] == [hit.chunk.id for hit in first]
    assert [hit.score for hit in second] == pytest.approx([hit.score for hit in first])
    assert cache.stats.hits == 2
    assert cache.stats.misses == 0


async def test_cached_ranking_matches_the_uncached_plugin(tmp_path: Path) -> None:
    hits = [
        _hit("c1", "короткий", source="a.md"),
        _hit("c2", "длинный текст", source="b.md"),
        _hit("c3", "средний", source="c.md"),
    ]
    direct = await _CountingReranker().rerank("запрос", hits, RerankOptions(top_n=3))

    cache = await _open(_CountingReranker(), tmp_path / "cache.sqlite")
    cached = await cache.rerank("запрос", hits, RerankOptions(top_n=3))
    await cache.aclose()

    assert [(hit.chunk.id, hit.score, hit.score_kind, hit.source) for hit in cached] == [
        (hit.chunk.id, hit.score, hit.score_kind, hit.source) for hit in direct
    ]


async def test_the_query_is_part_of_the_pair_key() -> None:
    assert pair_key("вопрос", "чанк") != pair_key("другой вопрос", "чанк")


async def test_the_same_chunk_with_another_query_is_a_miss(tmp_path: Path) -> None:
    inner = _CountingReranker()
    cache = await _open(inner, tmp_path / "cache.sqlite")
    hits = [_hit("c1", "чанк")]

    await cache.rerank("первый", hits, RerankOptions(top_n=1))
    await cache.rerank("второй", hits, RerankOptions(top_n=1))
    await cache.aclose()

    assert len(inner.calls) == 2
    assert cache.stats.hits == 0
    assert cache.stats.misses == 2


async def test_duplicate_texts_inside_one_request_are_scored_once(tmp_path: Path) -> None:
    inner = _CountingReranker()
    cache = await _open(inner, tmp_path / "cache.sqlite")

    out = await cache.rerank(
        "вопрос",
        [_hit("c1", "дубль"), _hit("c2", "дубль"), _hit("c3", "другой")],
        RerankOptions(top_n=3),
    )
    await cache.aclose()

    assert inner.calls == [("вопрос", ("дубль", "другой"))]
    duplicates = [hit for hit in out if hit.chunk.text == "дубль"]
    assert len(duplicates) == 2
    assert duplicates[0].score == duplicates[1].score


async def test_a_damaged_row_is_a_miss_not_a_crash(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite"
    cache = await _open(_CountingReranker(), path)
    hits = [_hit("c1", "первый"), _hit("c2", "второй")]
    await cache.rerank("вопрос", hits, RerankOptions(top_n=2))
    scope = cache.stats.scope
    await cache.aclose()

    db = sqlite3.connect(path)
    db.execute("UPDATE rerank_scores SET kind = '' WHERE key = ?", (pair_key("вопрос", "первый"),))
    db.execute(
        "UPDATE rerank_scores SET score = 1e999 WHERE key = ?",
        (pair_key("вопрос", "второй"),),
    )
    db.commit()
    db.close()

    inner = _CountingReranker()
    cache = await _open(inner, path)
    out = await cache.rerank("вопрос", hits, RerankOptions(top_n=2))
    await cache.aclose()

    assert len(out) == 2
    assert [text for _, texts in inner.calls for text in texts] == ["первый", "второй"]
    assert cache.stats.misses == 2
    assert scope == cache.stats.scope


async def test_scope_separates_two_models(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite"
    first, second = _Config(model="a"), _Config(model="b")

    cache = await _open(_CountingReranker(), path, first)
    await cache.rerank("вопрос", [_hit("c1", "чанк")], RerankOptions(top_n=1))
    await cache.aclose()

    other = _CountingReranker()
    cache = await _open(other, path, second)
    await cache.rerank("вопрос", [_hit("c1", "чанк")], RerankOptions(top_n=1))
    await cache.aclose()

    assert len(other.calls) == 1


async def test_top_n_cuts_the_merged_list_and_source_survives(tmp_path: Path) -> None:
    cache = await _open(_CountingReranker(), tmp_path / "cache.sqlite")
    hits = [_hit("c1", "xx", source="a.md"), _hit("c2", "xxxx", source="b.md")]

    out = await cache.rerank("q", hits, RerankOptions(top_n=1))
    await cache.aclose()

    assert [hit.chunk.id for hit in out] == ["c2"]
    assert out[0].source == "b.md"
    assert out[0].score_kind == "rerank"


SPEC = """
version: "2"
corpus: eval
corpus_version: smoke
options:
  chunk: {max_tokens: 800, overlap: 120, min_tokens: 24}
  embed: {batch: 32}
  retrieve: {k: 5, mode: dense, rrf_k: 60}
  rerank: {top_n: 3}
stages:
  - {port: ocr, plugin: replay}
  - {port: chunker, plugin: layout, config: {chars_per_token: 4.0}}
  - {port: embedder, plugin: smoke}
  - {port: store, plugin: fake}
  - {port: reranker, plugin: smoke}
"""


async def test_a_cached_eval_run_scores_the_same_and_keeps_the_namespace(
    tmp_path: Path,
) -> None:
    spec = tmp_path / "spec.yaml"
    spec.write_text(SPEC)
    plain = await run_eval(
        spec_path=spec, corpus_path=DATA, smoke=True, spans_per_document=1, limit=2
    )
    first = await run_eval(
        spec_path=spec,
        corpus_path=DATA,
        smoke=True,
        spans_per_document=1,
        limit=2,
        rerank_cache=tmp_path / "cache.sqlite",
    )
    second = await run_eval(
        spec_path=spec,
        corpus_path=DATA,
        smoke=True,
        spans_per_document=1,
        limit=2,
        rerank_cache=tmp_path / "cache.sqlite",
    )

    assert first.rerank_cache is not None
    assert second.rerank_cache is not None
    assert first.rerank_cache.misses > 0
    assert second.rerank_cache.hits > 0
    assert second.rerank_cache.misses == 0
    assert first.snapshot.namespace == plain.snapshot.namespace
    assert first.snapshot.scores == plain.snapshot.scores
    assert second.snapshot.scores == first.snapshot.scores
