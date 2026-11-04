"""Cache contract: what splits the key, what must not, and the engine's hit/miss path."""

from __future__ import annotations

import hashlib

import pytest
from ocr_unlimited_fakes import FakeClient, pdf_bytes
from ocrrag_core import Document, Page, RawDoc
from ocrrag_core.conformance import check_document_cache
from ocrrag_plugin_ocr_unlimited import UnlimitedOcr, UnlimitedSettings
from ocrrag_plugin_ocr_unlimited.cache import CACHE_VERSION, NullCache, engine_fingerprint
from pydantic import ValidationError


def _settings(**overrides: object) -> UnlimitedSettings:
    base = {"dpi": 72, "max_side": 600, "timeout_s": 30.0, "model_fp": "q4km-ru-r1"}
    return UnlimitedSettings.model_validate(base | overrides)


class RecordingCache:
    """In-memory `DocumentCache` that also records every key it was asked for."""

    def __init__(self, stored: Document | None = None) -> None:
        self.stored = stored
        self.gets: list[tuple[str, str]] = []
        self.puts: list[tuple[str, str, Document]] = []
        self.deletes: list[str] = []
        self.closed = False

    async def get(self, content_hash: str, engine_fp: str) -> Document | None:
        self.gets.append((content_hash, engine_fp))
        return self.stored

    async def put(self, content_hash: str, engine_fp: str, document: Document) -> None:
        self.puts.append((content_hash, engine_fp, document))
        self.stored = document

    async def delete(self, content_hash: str) -> None:
        self.deletes.append(content_hash)

    async def aclose(self) -> None:
        self.closed = True


class MemoryDocumentCache:
    """A faithful `DocumentCache`: one row per (content hash, engine fingerprint)."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], Document] = {}

    async def get(self, content_hash: str, engine_fp: str) -> Document | None:
        return self._rows.get((content_hash, engine_fp))

    async def put(self, content_hash: str, engine_fp: str, document: Document) -> None:
        self._rows[(content_hash, engine_fp)] = document

    async def delete(self, content_hash: str) -> None:
        for key in [key for key in self._rows if key[0] == content_hash]:
            del self._rows[key]

    async def aclose(self) -> None:
        self._rows.clear()


class _FirstWriteWinsCache(MemoryDocumentCache):
    """A second put for the same key is ignored: the old IR shadows the new one."""

    async def put(self, content_hash: str, engine_fp: str, document: Document) -> None:
        self._rows.setdefault((content_hash, engine_fp), document)


class _LeakyDeleteCache(MemoryDocumentCache):
    """delete() clears every document, not only the content hash it was given."""

    async def delete(self, content_hash: str) -> None:
        del content_hash
        self._rows.clear()


class _StrictDeleteCache(MemoryDocumentCache):
    """A repeated delete raises: a cleanup retry turns into a failed ingest."""

    async def delete(self, content_hash: str) -> None:
        keys = [key for key in self._rows if key[0] == content_hash]
        if not keys:
            raise KeyError(content_hash)
        for key in keys:
            del self._rows[key]


def _document(sha: str, source: str = "акт.pdf") -> Document:
    return Document(
        id=sha[:16],
        source=source,
        content_hash=sha,
        pages=(Page(index=0, width=1, height=1, blocks=()),),
        attrs={"ocr": "unlimited", "mode": "base", "dpi": "72"},
    )


async def _engine(client: FakeClient, cache: RecordingCache, **overrides: object) -> UnlimitedOcr:
    engine = UnlimitedOcr(client=client, cache=cache)
    await engine.setup(_settings(**overrides), {})
    return engine


def _pdf() -> RawDoc:
    return RawDoc(uri="акт.pdf", data=pdf_bytes(1), media_type="application/pdf")


def test_fingerprint_changes_with_every_output_setting() -> None:
    base = engine_fingerprint(_settings())
    changes: dict[str, object] = {
        "mode": "gundam",
        "strict_parse": True,
        "pages_per_request": 2,
        "dpi": 200,
        "max_side": 2600,
        "max_tokens_per_page": 4096,
        "no_repeat_ngram_size": 0,
        "no_repeat_ngram_window": 0,
        "model_fp": "q4km-ru-r2",
    }
    for field, value in changes.items():
        assert engine_fingerprint(_settings(**{field: value})) != base, field


def test_fingerprint_ignores_transport_and_cache_settings() -> None:
    base = engine_fingerprint(_settings())
    for overrides in (
        {"base_url": "http://10.0.0.2:8099"},
        {"timeout_s": 60.0},
        {"api_key": "secret"},
        {"cache_dsn": "postgresql://elsewhere/db", "cache_table": "other_table"},
        {"cache_pool_size": 4},
    ):
        assert engine_fingerprint(_settings(**overrides)) == base, overrides


def test_cache_version_is_part_of_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from ocrrag_plugin_ocr_unlimited import cache

    base = engine_fingerprint(_settings())
    assert engine_fingerprint(_settings()) == base, "the key must be deterministic"
    monkeypatch.setattr(cache, "CACHE_VERSION", f"{CACHE_VERSION}-next")
    assert engine_fingerprint(_settings()) != base


def test_enabling_the_cache_requires_a_checkpoint_id() -> None:
    with pytest.raises(ValidationError, match="model_fp"):
        _settings(cache_dsn="postgresql://ocrrag@localhost/ocrrag", model_fp="")


def test_cache_table_must_be_a_plain_identifier() -> None:
    with pytest.raises(ValidationError, match="cache_table"):
        _settings(cache_table="ocr; DROP TABLE chunks")


async def test_null_cache_is_a_miss_without_side_effects() -> None:
    cache = NullCache()
    assert await cache.get("sha", "fp") is None
    await cache.put("sha", "fp", _document("sha"))
    await cache.delete("sha")
    assert await cache.get("sha", "fp") is None
    await cache.aclose()


async def test_forget_document_drops_every_cached_fingerprint() -> None:
    cache = RecordingCache()
    engine = await _engine(FakeClient(), cache)

    await engine.forget_document("a" * 64)
    await engine.forget_document("")

    assert cache.deletes == ["a" * 64], "an empty hash is not a cache key"


async def test_miss_ocris_and_stores_under_content_hash_and_fingerprint() -> None:
    client = FakeClient()
    cache = RecordingCache()
    engine = await _engine(client, cache)

    raw = _pdf()
    document = await engine.to_document(raw)

    sha = hashlib.sha256(raw.data).hexdigest()
    assert len(client.calls) == 1
    assert cache.gets == [(sha, engine_fingerprint(_settings()))]
    assert len(cache.puts) == 1
    stored_sha, stored_fp, stored = cache.puts[0]
    assert (stored_sha, stored_fp) == (sha, engine_fingerprint(_settings()))
    assert stored.text == document.text


async def test_hit_skips_the_model_and_moves_the_source_uri() -> None:
    client = FakeClient()
    sha = hashlib.sha256(_pdf().data).hexdigest()
    cached = _document(sha, source="старое-имя.pdf")
    cache = RecordingCache(stored=cached)
    engine = await _engine(client, cache)

    document = await engine.to_document(_pdf())

    assert client.calls == []
    assert cache.puts == []
    assert document.content_hash == sha
    assert document.source == "акт.pdf", "the IR follows the bytes, not the old path"
    assert document.text == cached.text
    assert cached.source == "старое-имя.pdf", "the cached row must not be mutated"


async def test_hit_with_the_same_uri_returns_the_cached_object() -> None:
    sha = hashlib.sha256(_pdf().data).hexdigest()
    cached = _document(sha, source="акт.pdf")
    cache = RecordingCache(stored=cached)
    engine = await _engine(FakeClient(), cache)

    assert await engine.to_document(_pdf()) is cached


async def test_aclose_leaves_an_injected_cache_open() -> None:
    cache = RecordingCache()
    engine = await _engine(FakeClient(), cache)
    await engine.aclose()
    assert cache.closed is False


async def test_document_cache_conforms() -> None:
    await check_document_cache(MemoryDocumentCache())


async def test_cache_conformance_catches_a_lost_overwrite() -> None:
    with pytest.raises(AssertionError, match="replace the row"):
        await check_document_cache(_FirstWriteWinsCache())


async def test_cache_conformance_catches_a_leaked_document() -> None:
    with pytest.raises(AssertionError, match="leaked another document"):
        await check_document_cache(_LeakyDeleteCache())


async def test_cache_conformance_catches_a_delete_that_is_not_idempotent() -> None:
    with pytest.raises(KeyError):
        await check_document_cache(_StrictDeleteCache())
