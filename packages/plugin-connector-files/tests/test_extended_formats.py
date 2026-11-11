"""New file types are both discovered and assigned the correct media type."""

from pathlib import Path

from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_connector_files import FilesConnector, FilesSettings


async def test_default_patterns_and_media_types_for_new_formats(tmp_path: Path) -> None:
    expected = {
        "slide.pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "scan.gif": "image/gif",
        "readme.markdown": "text/markdown",
        "page.htm": "text/html",
        "page.html": "text/html",
    }
    for name in expected:
        (tmp_path / name).write_bytes(b"test")
    connector = FilesConnector()
    await connector.setup(FilesSettings(root=tmp_path), PluginDeps())
    try:
        refs = [ref async for ref in connector.discover()]
        assert {ref.uri for ref in refs} == set(expected)
        for ref in refs:
            assert (await connector.fetch(ref)).media_type == expected[ref.uri]
    finally:
        await connector.aclose()
