"""Connector conformance: discovery and fetch agree on uris and payloads."""

from __future__ import annotations

from ..ports import Connector
from .plugin import check_plugin_identity


async def check_connector(connector: Connector, *, min_refs: int = 1) -> None:
    check_plugin_identity("connector", connector)

    refs = [ref async for ref in connector.discover()]
    assert len(refs) >= min_refs, f"discover() returned {len(refs)} refs, expected >= {min_refs}"
    uris = [ref.uri for ref in refs]
    assert len(uris) == len(set(uris)), "discover() returned duplicate uris"

    for ref in refs[:3]:
        raw = await connector.fetch(ref)
        assert raw.uri == ref.uri, f"fetch() uri {raw.uri!r} != ref {ref.uri!r}"
        assert raw.data, f"fetch() returned empty payload for {ref.uri}"
        assert raw.media_type, f"fetch() returned no media_type for {ref.uri}"
        assert isinstance(raw.data, bytes), "fetch() must return bytes, not str"
