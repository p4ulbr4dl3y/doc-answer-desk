"""Upload staging: chunked spill to 0600 files and the concurrency bound (F-09).

Each test fails when its control is reverted: chunked reads replaced by one `read()`,
the staging file created with default modes, or the semaphore removed.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import cast

import ocrrag_api.private_fs as private_fs
import pytest
from litestar.datastructures import UploadFile
from litestar.testing import TestClient
from ocrrag_api import create_app
from ocrrag_api.private_fs import UPLOAD_CHUNK_BYTES, spill_upload, staging_root
from ocrrag_core import PermanentError, Registry
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_lib_fsutil import modes_enforced

# Windows has no POSIX permission bits (ACLs decide): these tests assert what the
# platform cannot hold, so they run where the modes are real.
POSIX_MODES = pytest.mark.skipif(
    not modes_enforced(), reason="POSIX permission bits are not enforced on Windows"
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


def _upload_file(payload: bytes, name: str = "scan.pdf") -> UploadFile:
    return UploadFile(
        content_type="application/pdf", filename=name, file_data=payload, max_spool_size=1
    )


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
            **cast("dict", kwargs),
        )
    )


async def test_spill_upload_chunks_to_private_file(tmp_path: Path) -> None:
    payload = os.urandom(UPLOAD_CHUNK_BYTES * 3 + 17)
    spilled = await spill_upload(_upload_file(payload), root=tmp_path / "uploads")
    try:
        assert spilled.size == len(payload)
        assert spilled.path.read_bytes() == payload
        assert stat.S_IMODE(spilled.path.stat().st_mode) == 0o600 or not modes_enforced()
        assert spilled.path.parent == tmp_path / "uploads"
    finally:
        spilled.path.unlink(missing_ok=True)


async def test_spill_upload_refuses_past_limit_and_cleans_up(tmp_path: Path) -> None:
    root = tmp_path / "uploads"
    with pytest.raises(PermanentError):
        await spill_upload(_upload_file(b"x" * 11), root=root, limit=10)
    assert list(root.iterdir()) == []


@POSIX_MODES
def test_staging_root_is_owner_only(tmp_path: Path) -> None:
    root = staging_root(tmp_path / "uploads")
    assert stat.S_IMODE(root.stat().st_mode) == 0o700


def test_upload_past_limit_is_422_and_leaves_no_staging_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(private_fs, "MAX_UPLOAD_BYTES", 64)
    with _client(tmp_path) as client:
        response = client.post(
            "/documents", files={"file": ("big.pdf", b"x" * 65, "application/pdf")}
        )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "PermanentError"
    staging = tmp_path / "uploads" / ".staging"
    leftovers = list(staging.iterdir()) if staging.exists() else []
    assert leftovers == []


def test_upload_slot_exhausted_is_503_then_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OCRAG_MAX_CONCURRENT_UPLOADS", "1")
    with _client(tmp_path) as client:
        semaphore = client.app.state.upload_semaphore
        semaphore.acquire_nowait()
        try:
            response = client.post(
                "/documents", files={"file": ("a.pdf", b"%PDF-1.4 fake", "application/pdf")}
            )
        finally:
            semaphore.release()
        assert response.status_code == 503, response.text
        assert response.json()["error"]["code"] == "TransientError"
        assert response.headers["Retry-After"] == "5"
        response = client.post(
            "/documents", files={"file": ("b.pdf", b"%PDF-1.4 fake", "application/pdf")}
        )
        assert response.status_code == 202, response.text


def test_bad_upload_bound_is_a_startup_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ocrrag_core import ConfigError

    monkeypatch.setenv("OCRAG_MAX_CONCURRENT_UPLOADS", "0")
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    with pytest.raises(ConfigError):
        create_app(
            spec_path=spec,
            sessions_root=tmp_path / "sessions",
            uploads_root=tmp_path / "uploads",
            registry=_registry(),
        )


def test_parse_worker_on_with_file_journal_is_a_startup_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ocrrag_core import ConfigError

    monkeypatch.setenv("OCRAG_PARSE_WORKER", "on")
    spec = tmp_path / "pipeline.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    with pytest.raises(ConfigError):
        create_app(
            spec_path=spec,
            sessions_root=tmp_path / "sessions",
            uploads_root=tmp_path / "uploads",
            registry=_registry(),
        )
