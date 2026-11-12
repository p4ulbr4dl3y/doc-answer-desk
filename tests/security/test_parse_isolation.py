"""Untrusted input in isolation (F-09, F-11, F-12; plan tests 21–22).

Each test fails when its control is reverted: the 0600 trace write, the setup refusal of
a shared trace directory, the chunked spill, or the staging semaphore.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

import anyio
import httpx
import pytest
from litestar.testing import TestClient
from ocrrag_api import create_app
from ocrrag_core import AnswerOptions, Chunk, ConfigError, Hit, Registry
from ocrrag_core.ports import PluginDeps
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_plugin_answerer_agent.answerer import AgentAnswerer
from ocrrag_plugin_answerer_agent.settings import (
    AgentSettings,
)
from ocrrag_plugin_answerer_agent.settings import (
    append_trace as _append_agent_trace,
)
from ocrrag_plugin_answerer_plain.answerer import PlainAnswerer
from ocrrag_plugin_answerer_plain.settings import (
    PlainSettings,
)
from ocrrag_plugin_answerer_plain.settings import (
    append_trace as _append_plain_trace,
)
from ocrrag_plugin_answerer_plain.settings import (
    checked_trace_path as _checked_trace_path,
)

SPEC = """
version: "2"
corpus: test
corpus_version: v1
options:
  chunk: {min_tokens: 1}
stages:
  - {port: connector, plugin: fake}
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""


def _hit(chunk_id: str, text: str) -> Hit:
    return Hit(
        chunk=Chunk(id=chunk_id, document_id="d", text=text, order=0, page_from=0, page_to=0),
        score=0.5,
        score_kind="cosine",
    )


def _chat_reply(text: str) -> httpx.Response:
    payload = {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
    return httpx.Response(200, json=payload)


def _registry() -> Registry:
    registry = Registry()
    registry.register_instance("connector", FakeConnector({}))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    return registry


def _client(tmp_path: Path, **kwargs: object) -> TestClient:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    return TestClient(
        create_app(
            spec_path=spec,
            sessions_root=tmp_path / "sessions",
            uploads_root=tmp_path / "uploads",
            page_cache_root=tmp_path / "pages",
            jobs_root=tmp_path / "jobs",
            layouts_path=tmp_path / "layouts.json",
            registry=_registry(),
            **kwargs,  # type: ignore[arg-type]
        )
    )


async def _plain_answerer(trace: Path) -> PlainAnswerer:
    def handler(request: httpx.Request) -> httpx.Response:
        return _chat_reply("Штраф 500 [d:2]")

    plugin = PlainAnswerer(transport=httpx.MockTransport(handler))
    await plugin.setup(PlainSettings(base_url="http://test", model="t", trace_path=str(trace)), {})
    return plugin


# --- 21: traces are private (F-12) -------------------------------------------


async def test_21_plain_trace_is_created_0600(tmp_path: Path) -> None:
    trace = tmp_path / "trace.jsonl"
    plugin = await _plain_answerer(trace)
    try:
        await plugin.answer(
            "какой штраф", [_hit("d:2", "штраф 500")], AnswerOptions(auto_citations=False)
        )
    finally:
        await plugin.aclose()
    assert trace.is_file()
    assert stat.S_IMODE(trace.stat().st_mode) == 0o600
    record = json.loads(trace.read_text(encoding="utf-8").splitlines()[0])
    assert record["query"] == "какой штраф"


async def test_21_agent_trace_is_created_0600(tmp_path: Path) -> None:
    trace = tmp_path / "agent.jsonl"
    _append_agent_trace(trace, {"query": "q"})
    assert stat.S_IMODE(trace.stat().st_mode) == 0o600
    _append_plain_trace(trace, {"query": "q2"})
    assert stat.S_IMODE(trace.stat().st_mode) == 0o600


async def test_21_preexisting_0644_trace_is_tightened(tmp_path: Path) -> None:
    trace = tmp_path / "old.jsonl"
    trace.write_text("{}\n", encoding="utf-8")
    os.chmod(trace, 0o644)
    _append_plain_trace(trace, {"query": "q"})
    assert stat.S_IMODE(trace.stat().st_mode) == 0o600


async def test_21_setup_refuses_a_shared_trace_directory(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    os.chmod(shared, 0o777)
    with pytest.raises(ConfigError):
        _checked_trace_path(str(shared / "trace.jsonl"))
    plain = PlainAnswerer(transport=httpx.MockTransport(_chat_reply))
    with pytest.raises(ConfigError):
        await plain.setup(
            PlainSettings(base_url="http://test", trace_path=str(shared / "t.jsonl")), {}
        )
    agent = AgentAnswerer(transport=httpx.MockTransport(_chat_reply))

    async def search(query: str, k: int | None = None, flt: object = None) -> list:
        return []

    with pytest.raises(ConfigError):
        await agent.setup(
            AgentSettings(base_url="http://test", trace_path=str(shared / "t.jsonl")),
            PluginDeps(search=search),
        )


# --- 22: uploads are bounded (F-09) ------------------------------------------


class _ChunkedBody:
    """An upload body that records the largest single read: chunking made observable."""

    def __init__(self, payload: bytes) -> None:
        self._view = memoryview(payload)
        self.max_read = 0
        self.closed = False

    async def read(self, size: int = -1) -> bytes:
        if not self._view:
            return b""
        piece = self._view[:size] if size >= 0 else self._view
        self._view = self._view[len(piece) :]
        self.max_read = max(self.max_read, len(piece))
        return bytes(piece)

    async def close(self) -> None:
        self.closed = True


async def test_22_upload_is_read_in_chunks(tmp_path: Path) -> None:
    from ocrrag_api.private_fs import UPLOAD_CHUNK_BYTES, spill_upload

    payload = os.urandom(UPLOAD_CHUNK_BYTES * 3 + 17)
    body = _ChunkedBody(payload)
    spilled = await spill_upload(body, root=tmp_path / "uploads")  # type: ignore[arg-type]
    try:
        assert spilled.size == len(payload)
        assert spilled.digest == hashlib.sha256(payload).hexdigest()
        assert body.max_read <= UPLOAD_CHUNK_BYTES
        assert body.closed
        assert stat.S_IMODE(spilled.path.stat().st_mode) == 0o600
    finally:
        spilled.path.unlink(missing_ok=True)


def test_22_exhausted_staging_slots_answer_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OCRAG_MAX_CONCURRENT_UPLOADS", "2")
    with _client(tmp_path) as client:
        semaphore = client.app.state.upload_semaphore
        held = 0
        try:
            while True:
                semaphore.acquire_nowait()
                held += 1
        except anyio.WouldBlock:
            pass
        assert held == 2
        try:
            response = client.post(
                "/documents", files={"file": ("a.pdf", b"%PDF-1.4 fake", "application/pdf")}
            )
        finally:
            for _ in range(held):
                semaphore.release()
        assert response.status_code == 503, response.text
        assert response.json()["error"]["code"] == "TransientError"
        assert response.headers["Retry-After"] == "5"


def test_22_default_staging_bound_is_four(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        semaphore = client.app.state.upload_semaphore
        held = 0
        try:
            while True:
                semaphore.acquire_nowait()
                held += 1
        except anyio.WouldBlock:
            pass
        finally:
            for _ in range(held):
                semaphore.release()
        assert held == 4
