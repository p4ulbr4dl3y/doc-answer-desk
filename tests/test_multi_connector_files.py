"""Two real `files` roots behind one `multi` connector, wired the way a spec wires them.

The multi plugin's own tests use in-memory mounts: a plugin may not import another
(ARCH003). This is the cross-plugin half: entry points resolve, and the root boundary of
one mount holds against a uri that names another.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from ocrrag_core.conformance.connector import check_connector
from ocrrag_core.errors import ConfigError, PermanentError
from ocrrag_core.ports import PluginDeps
from ocrrag_core.registry import Registry
from ocrrag_core.types import SourceRef
from ocrrag_plugin_connector_multi import MultiConnector, MultiSettings


async def _connector(tmp_path: Path) -> MultiConnector:
    legal = tmp_path / "legal"
    inbox = tmp_path / "inbox"
    (legal / "2024").mkdir(parents=True)
    inbox.mkdir()
    (legal / "2024" / "contract.pdf").write_bytes(b"%PDF-1.4 contract")
    (legal / "note.txt").write_bytes(b"legal note")
    (inbox / "note.txt").write_bytes(b"inbox note")
    (inbox / "scan.png").write_bytes(b"\x89PNG scan")
    (inbox / "link.txt").symlink_to(legal / "note.txt")

    registry = Registry()
    registry.load()
    connector = registry.create("connector", "multi")
    assert isinstance(connector, MultiConnector)
    settings = MultiSettings.model_validate(
        {
            "mounts": [
                {"name": "legal", "plugin": "files", "config": {"root": str(legal)}},
                {
                    "name": "inbox",
                    "plugin": "files",
                    "config": {"root": str(inbox), "patterns": ["**/*.txt"]},
                },
            ]
        }
    )
    await connector.setup(settings, PluginDeps())
    return connector


async def test_conformance_over_two_roots(tmp_path: Path) -> None:
    connector = await _connector(tmp_path)
    try:
        await check_connector(connector, min_refs=3)
    finally:
        await connector.aclose()


async def test_each_root_keeps_its_own_patterns_and_names(tmp_path: Path) -> None:
    connector = await _connector(tmp_path)

    refs = [ref async for ref in connector.discover()]

    # `scan.png` is outside the inbox patterns; `link.txt` leaves the inbox root.
    assert [ref.uri for ref in refs] == [
        "legal/2024/contract.pdf",
        "legal/note.txt",
        "inbox/note.txt",
    ]
    assert (await connector.fetch(SourceRef(uri="legal/note.txt"))).data == b"legal note"
    inbox_note = await connector.fetch(SourceRef(uri="inbox/note.txt"))
    assert inbox_note.data == b"inbox note"
    assert inbox_note.uri == "inbox/note.txt"
    assert inbox_note.media_type == "text/plain"
    assert connector.describe().location == (
        f"legal={(tmp_path / 'legal').resolve()}; inbox={(tmp_path / 'inbox').resolve()}"
    )


async def test_one_mount_cannot_read_another_mounts_root(tmp_path: Path) -> None:
    connector = await _connector(tmp_path)
    absolute = (tmp_path / "legal" / "note.txt").resolve()

    for uri in (
        "inbox/../legal/note.txt",
        "inbox/link.txt",
        f"inbox/{absolute}",
        "legal/2024/../../inbox/note.txt",
    ):
        with pytest.raises(ConfigError, match="outside the connector root"):
            await connector.fetch(SourceRef(uri=uri))
    with pytest.raises(PermanentError, match="no mount serves"):
        await connector.fetch(SourceRef(uri="../legal/note.txt"))
