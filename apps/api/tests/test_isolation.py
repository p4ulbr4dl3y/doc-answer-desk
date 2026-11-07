"""The test suite must not touch the developer's real credentials.

`KeyStore.aclose()` flushes the in-memory snapshot on every app shutdown, so a test that
builds an app without a private path rewrites `~/.local/share/ocrrag/keys.json` - and reads
whatever a previous run left there. These tests pin the fixture that redirects HOME and the
`OCRAG_*` overrides, and prove the ambient home is byte-for-byte unchanged.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from litestar.testing import TestClient
from ocrrag_api import create_app
from ocrrag_services.keys import KeyStore
from ocrrag_core import Registry
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)

SPEC = """
version: "2"
corpus: isolation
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


def _registry() -> Registry:
    registry = Registry()
    registry.register_instance("connector", FakeConnector({"act.txt": b"act"}))
    registry.register_instance("ocr", FakeOcr())
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", FakeStore())
    registry.register_instance("answerer", FakeAnswerer())
    return registry


def _snapshot(path: Path) -> tuple[int, int, bytes] | None:
    if not path.exists():
        return None
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size, path.read_bytes()


def _real_keys(real_home: Path) -> Path:
    return real_home / ".local" / "share" / "ocrrag" / "keys.json"


def test_the_default_key_store_follows_the_isolated_home(tmp_path: Path) -> None:
    store = KeyStore.open()

    assert store.path == Path(os.environ["OCRAG_KEYS_FILE"])
    assert tmp_path in store.path.parents


def test_the_api_writes_and_flushes_keys_only_into_the_isolated_home(
    tmp_path: Path, real_home: Path
) -> None:
    real_keys = _real_keys(real_home)
    before = _snapshot(real_keys)
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    app = create_app(
        spec_path=spec,
        sessions_root=tmp_path / "sessions",
        uploads_root=tmp_path / "uploads",
        page_cache_root=tmp_path / "pages",
        jobs_root=tmp_path / "jobs",
        layouts_path=tmp_path / "layouts.json",
        registry=_registry(),
    )

    with TestClient(app) as client:
        created = client.post("/keys", json={"name": "Изолированный", "scopes": ["ask"]})
        assert created.status_code == 201, created.text

    isolated = Path(os.environ["OCRAG_KEYS_FILE"])
    assert isolated.is_file(), "the app must flush its keys into the test's own home"
    assert tmp_path in isolated.parents
    assert json.loads(isolated.read_text(encoding="utf-8"))["keys"][0]["name"] == "Изолированный"
    assert _snapshot(real_keys) == before, "the ambient keys file changed during the test"
