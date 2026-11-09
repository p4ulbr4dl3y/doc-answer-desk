"""Files connector: conformance, deterministic discovery, media types, no traversal."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from ocrrag_core.conformance.connector import check_connector
from ocrrag_core.errors import ConfigError, PermanentError, UnsupportedFormat
from ocrrag_core.ports import Connector
from ocrrag_core.types import SourceRef
from ocrrag_plugin_connector_files import DEFAULT_PATTERNS, FilesConnector, FilesSettings


async def _connector(root: Path, **config: object) -> FilesConnector:
    connector = FilesConnector()
    await connector.setup(FilesSettings(root=root, **config), {})
    return connector


def _tree(root: Path) -> Path:
    (root / "docs").mkdir()
    (root / "docs" / "policy.pdf").write_bytes(b"%PDF-1.4 fake")
    (root / "scan.png").write_bytes(b"\x89PNG fake")
    (root / "photo.jpeg").write_bytes(b"\xff\xd8 fake")
    (root / "UPPER.JPEG").write_bytes(b"\xff\xd8 fake")
    (root / "notes.txt").write_bytes(b"hello")
    (root / "readme.md").write_bytes(b"# hi")
    (root / "archive.zip").write_bytes(b"PK")
    (root / "secret.bin").write_bytes(b"\x00")
    (root / ".hidden.txt").write_bytes(b"nope")
    (root / ".git").mkdir()
    (root / ".git" / "config.txt").write_bytes(b"nope")
    (root / "docs" / ".cache.png").write_bytes(b"nope")
    return root


async def _refs(connector: FilesConnector) -> list[SourceRef]:
    return [ref async for ref in connector.discover()]


async def test_conformance(tmp_path: Path) -> None:
    connector = await _connector(_tree(tmp_path))
    await check_connector(connector)


def test_port_is_structural() -> None:
    assert isinstance(FilesConnector(), Connector)
    assert not isinstance(object(), Connector)


async def test_discovery_is_sorted_and_filtered(tmp_path: Path) -> None:
    connector = await _connector(_tree(tmp_path))
    refs = await _refs(connector)

    assert [ref.uri for ref in refs] == [
        "docs/policy.pdf",
        "notes.txt",
        "photo.jpeg",
        "readme.md",
        "scan.png",
    ]
    assert [ref.uri for ref in await _refs(connector)] == [ref.uri for ref in refs]
    for ref in refs:
        assert ref.attrs["size"]
        assert ref.attrs["mtime"]


async def test_empty_root_discovers_nothing(tmp_path: Path) -> None:
    connector = await _connector(tmp_path)
    assert await _refs(connector) == []


async def test_custom_patterns(tmp_path: Path) -> None:
    connector = await _connector(_tree(tmp_path), patterns=("**/*.txt",))
    assert [ref.uri for ref in await _refs(connector)] == ["notes.txt"]


async def test_patterns_are_case_sensitive(tmp_path: Path) -> None:
    """Patterns are plain pathlib globs: an upper-case extension needs its own pattern."""
    connector = await _connector(_tree(tmp_path), patterns=("**/*.JPEG",))
    assert [ref.uri for ref in await _refs(connector)] == ["UPPER.JPEG"]
    # the media type lookup itself is case-insensitive
    raw = await connector.fetch(SourceRef(uri="UPPER.JPEG"))
    assert raw.media_type == "image/jpeg"


async def test_fetch_media_type_and_hash(tmp_path: Path) -> None:
    connector = await _connector(_tree(tmp_path))
    by_uri = {ref.uri: ref for ref in await _refs(connector)}

    expected = {
        "docs/policy.pdf": "application/pdf",
        "scan.png": "image/png",
        "photo.jpeg": "image/jpeg",
        "notes.txt": "text/plain",
        "readme.md": "text/markdown",
    }
    for uri, media_type in expected.items():
        raw = await connector.fetch(by_uri[uri])
        assert raw.uri == uri
        assert raw.media_type == media_type
        assert raw.content_hash == hashlib.sha256(raw.data).hexdigest()
        assert raw.data == (tmp_path / uri).read_bytes()


async def test_discovers_webp_tiff_bmp(tmp_path: Path) -> None:
    (tmp_path / "scan.webp").write_bytes(b"webp")
    (tmp_path / "contract.tiff").write_bytes(b"tiff")
    (tmp_path / "fax.tif").write_bytes(b"tif")
    (tmp_path / "photo.bmp").write_bytes(b"bmp")
    (tmp_path / "doc.docx").write_bytes(b"docx")
    (tmp_path / "sheet.xlsx").write_bytes(b"xlsx")
    (tmp_path / "data.csv").write_bytes(b"csv")
    connector = await _connector(tmp_path)
    refs = {ref.uri: ref for ref in await _refs(connector)}
    assert (await connector.fetch(refs["scan.webp"])).media_type == "image/webp"
    assert (
        await connector.fetch(refs["doc.docx"])
    ).media_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert (
        await connector.fetch(refs["sheet.xlsx"])
    ).media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert (await connector.fetch(refs["data.csv"])).media_type == "text/csv"
    assert (await connector.fetch(refs["contract.tiff"])).media_type == "image/tiff"
    assert (await connector.fetch(refs["fax.tif"])).media_type == "image/tiff"
    assert (await connector.fetch(refs["photo.bmp"])).media_type == "image/bmp"


async def test_path_traversal_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    connector = await _connector(root)

    for uri in ("../outside.txt", str(outside), "docs/../../outside.txt"):
        with pytest.raises(ConfigError):
            await connector.fetch(SourceRef(uri=uri))


async def test_a_symlink_outside_the_root_is_not_discovered(tmp_path: Path) -> None:
    """A link can sit under the root while its target does not: discovery must resolve it."""
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    (root / "leak.txt").symlink_to(outside)
    connector = await _connector(root)

    assert await _refs(connector) == []


async def test_missing_and_unsupported_files(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    connector = await _connector(root)

    with pytest.raises(PermanentError):
        await connector.fetch(SourceRef(uri="docs/absent.pdf"))
    with pytest.raises(UnsupportedFormat):
        await connector.fetch(SourceRef(uri="secret.bin"))


async def test_missing_root_is_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        await _connector(tmp_path / "absent")


def test_defaults() -> None:
    assert FilesSettings(root=Path(".")).patterns == DEFAULT_PATTERNS
    assert ".pdf" in " ".join(DEFAULT_PATTERNS)
    with pytest.raises(ValueError, match="root"):
        FilesSettings.model_validate({"patterns": ["**/*.txt"]})
