"""Connector conformance: discovery, description and fetch agree on uris and payloads."""

from __future__ import annotations

from ..ports import Connector
from ..types import ConnectorInfo
from .plugin import check_plugin_identity


async def check_connector(connector: Connector, *, min_refs: int = 1) -> None:
    check_plugin_identity("connector", connector)

    info = connector.describe()
    assert isinstance(info, ConnectorInfo), (
        f"describe() returned {type(info).__name__}, expected ConnectorInfo"
    )
    assert isinstance(info.name, str), "describe() name must be a str"
    assert info.name, "describe() returned an empty name"
    assert isinstance(info.location, str), "describe() location must be a str"
    assert connector.describe() == info, "describe() is not idempotent: two calls disagree"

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
