"""API-level tests for Quality Service auto-escalation across ask transports."""

from __future__ import annotations

import json
from pathlib import Path

from litestar.testing import TestClient
from ocrrag_api import create_app
from ocrrag_core import Answer, AnswerOptions, Capabilities, Hit, PluginDeps, Registry
from ocrrag_core.testing import FakeChunker, FakeConnector, FakeEmbedder, FakeOcr, FakeStore
from pydantic import BaseModel, ConfigDict


class _AlwaysEscalateSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _AlwaysEscalateAnswerer:
    name = "always_escalate"
    protocol_version = "answerer@2"
    settings_model = _AlwaysEscalateSettings
    capabilities = Capabilities()

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        pass

    async def aclose(self) -> None:
        pass

    async def answer(self, query: str, hits: list[Hit], opts: AnswerOptions) -> Answer:
        return Answer(
            text="В регламенте нет сведений по этому вопросу.",
            citations=(),
            grounding="answerer",
            refused=True,
            attrs={"decision": "escalate", "missing_topic": "Неизвестный регламент"},
        )


SPEC = """
version: "2"
corpus: quality_stream
corpus_version: v1
options:
  chunk: {min_tokens: 1}
stages:
  - {port: connector, plugin: fake}
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: always_escalate}
"""


def test_sessionless_ask_stream_mints_quality_ticket_like_post_ask(tmp_path: Path) -> None:
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    registry = Registry()
    registry.register_instance("connector", FakeConnector({"a.txt": b"reg"}))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", _AlwaysEscalateAnswerer())

    client = TestClient(
        create_app(
            spec_path=spec,
            sessions_root=tmp_path / "sessions",
            uploads_root=tmp_path / "uploads",
            page_cache_root=tmp_path / "pages",
            jobs_root=tmp_path / "jobs",
            keys_path=tmp_path / "keys.json",
            layouts_path=tmp_path / "layouts.json",
            registry=registry,
        )
    )
    with client:
        resp = client.post("/v1/ask/stream", json={"query": "Где правило про архив?"})
        assert resp.status_code == 200
        events: list[tuple[str, str]] = []
        current_event = ""
        for line in resp.text.splitlines():
            if line.startswith("event: "):
                current_event = line.removeprefix("event: ").strip()
            elif line.startswith("data: "):
                events.append((current_event, line.removeprefix("data: ").strip()))
        answer_payloads = [json.loads(data) for ev, data in events if ev == "answer"]
        assert len(answer_payloads) == 1
        answer = answer_payloads[0]["answer"]
        assert answer["decision"] == "escalate"
        assert answer["ticket_id"] == "sk-0001"
        assert answer["ticket_number"] == "СК-0001"
