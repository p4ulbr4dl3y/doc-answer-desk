"""Multi connector: conformance, uri prefixes, routing, lifecycle and refused configs."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping

import pytest
from ocrrag_core.conformance.connector import check_connector
from ocrrag_core.errors import (
    ConfigError,
    PermanentError,
    PluginLoadError,
    PluginNotFound,
    ProtocolMismatch,
    TransientError,
)
from ocrrag_core.ports import Connector, PluginDeps
from ocrrag_core.types import Capabilities, ConnectorInfo, RawDoc, SourceRef
from ocrrag_plugin_connector_multi import MultiConnector, MultiSettings, multi
from pydantic import BaseModel, ConfigDict, ValidationError


class _Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    place: str = ""
    fail_setup: bool = False
    fail_close: bool = False
    fail_discover: bool = False


class _Memory:
    """A connector over a dict, with switches for every way a mount can fail."""

    name = "memory"
    protocol_version = "connector@2"
    settings_model: type[BaseModel] = _Settings
    capabilities = Capabilities()

    def __init__(self, docs: Mapping[str, bytes], log: list[str]) -> None:
        self._docs = dict(docs)
        self._log = log
        self._settings = _Settings()

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self._settings = _Settings.model_validate(config)
        self._log.append(f"setup:{self._settings.place}")
        if self._settings.fail_setup:
            raise ConfigError("setup refused")

    async def aclose(self) -> None:
        self._log.append(f"close:{self._settings.place}")
        if self._settings.fail_close:
            raise TransientError("close failed")

    def describe(self) -> ConnectorInfo:
        return ConnectorInfo(name=self.name, location=self._settings.place)

    async def discover(self) -> AsyncIterator[SourceRef]:
        if self._settings.fail_discover:
            raise TransientError("share is offline")
        for uri in sorted(self._docs):
            yield SourceRef(uri=uri, attrs={"size": str(len(self._docs[uri]))})

    async def fetch(self, ref: SourceRef) -> RawDoc:
        if ref.uri not in self._docs:
            raise PermanentError(f"no such document: {ref.uri}")
        return RawDoc(uri=ref.uri, data=self._docs[ref.uri], media_type="text/plain")


class _OldProtocol(_Memory):
    protocol_version = "connector@1"


Factories = Mapping[str, Callable[[], object]]


def _loader(factories: Factories) -> Callable[[str], Callable[[], object]]:
    def load(plugin: str) -> Callable[[], object]:
        return factories[plugin]

    return load


def _two_sources(log: list[str]) -> Factories:
    return {
        "contracts": lambda: _Memory({"2024/a.txt": b"alpha", "b.txt": b"beta"}, log),
        "scans": lambda: _Memory({"a.txt": b"gamma", "deep/dir/c.txt": b"delta"}, log),
    }


def _mounts(*mounts: tuple[str, str] | tuple[str, str, dict[str, object]]) -> MultiSettings:
    return MultiSettings.model_validate(
        {
            "mounts": [
                {"name": mount[0], "plugin": mount[1], "config": mount[2] if len(mount) > 2 else {}}
                for mount in mounts
            ]
        }
    )


async def _connector(log: list[str] | None = None) -> MultiConnector:
    connector = MultiConnector(_loader(_two_sources(log if log is not None else [])))
    await connector.setup(
        _mounts(
            ("legal", "contracts", {"place": "/data/contracts"}),
            ("inbox", "scans", {"place": "/mnt/scans"}),
        ),
        PluginDeps(),
    )
    return connector


async def _uris(connector: MultiConnector) -> list[str]:
    return [ref.uri async for ref in connector.discover()]


async def test_conformance() -> None:
    await check_connector(await _connector(), min_refs=4)


def test_port_is_structural() -> None:
    assert isinstance(MultiConnector(), Connector)


async def test_every_uri_carries_its_mount_name() -> None:
    """Mounts are walked in config order; the same inner uri in two mounts stays distinct."""
    connector = await _connector()

    assert await _uris(connector) == [
        "legal/2024/a.txt",
        "legal/b.txt",
        "inbox/a.txt",
        "inbox/deep/dir/c.txt",
    ]
    assert await _uris(connector) == await _uris(connector)


async def test_source_attrs_pass_through() -> None:
    connector = await _connector()
    refs = {ref.uri: ref async for ref in connector.discover()}

    assert refs["legal/b.txt"].attrs == {"size": "4"}


async def test_fetch_goes_to_the_mount_the_uri_names() -> None:
    connector = await _connector()

    for uri, data in (
        ("legal/2024/a.txt", b"alpha"),
        ("inbox/a.txt", b"gamma"),
        ("inbox/deep/dir/c.txt", b"delta"),
    ):
        raw = await connector.fetch(SourceRef(uri=uri))
        assert raw.uri == uri
        assert raw.data == data
        assert raw.media_type == "text/plain"


async def test_a_uri_no_mount_serves_is_a_permanent_error() -> None:
    connector = await _connector()

    for uri in ("removed/a.txt", "legal", "legal/", "/a.txt", "../legal/b.txt", ""):
        with pytest.raises(PermanentError, match="no mount serves"):
            await connector.fetch(SourceRef(uri=uri))


async def test_a_mount_does_not_serve_another_mounts_document() -> None:
    """`b.txt` exists only under `legal`: asking `inbox` for it is the inner refusal."""
    connector = await _connector()

    with pytest.raises(PermanentError, match=r"no such document: b\.txt"):
        await connector.fetch(SourceRef(uri="inbox/b.txt"))


async def test_describe_lists_every_mount() -> None:
    connector = await _connector()

    assert connector.describe() == ConnectorInfo(
        name="multi", location="legal=/data/contracts; inbox=/mnt/scans"
    )


async def test_one_failing_mount_fails_the_whole_discovery() -> None:
    """A partial listing would make a scan report the offline mount's documents missing."""
    connector = MultiConnector(_loader(_two_sources([])))
    await connector.setup(
        _mounts(("legal", "contracts"), ("inbox", "scans", {"fail_discover": True})),
        PluginDeps(),
    )

    with pytest.raises(TransientError, match="share is offline"):
        await _uris(connector)


async def test_a_source_without_a_uri_is_refused() -> None:
    connector = MultiConnector(_loader({"blank": lambda: _Memory({"": b"x"}, [])}))
    await connector.setup(_mounts(("legal", "blank")), PluginDeps())

    with pytest.raises(ConfigError, match="without a uri"):
        await _uris(connector)


async def test_aclose_closes_every_mount_in_reverse_and_is_idempotent() -> None:
    log: list[str] = []
    connector = await _connector(log)

    await connector.aclose()
    await connector.aclose()

    assert log == [
        "setup:/data/contracts",
        "setup:/mnt/scans",
        "close:/mnt/scans",
        "close:/data/contracts",
    ]
    assert await _uris(connector) == []


async def test_a_failing_close_does_not_strand_the_other_mounts() -> None:
    log: list[str] = []
    connector = MultiConnector(_loader(_two_sources(log)))
    await connector.setup(
        _mounts(
            ("legal", "contracts", {"place": "first"}),
            ("inbox", "scans", {"place": "second", "fail_close": True}),
        ),
        PluginDeps(),
    )

    with pytest.raises(TransientError, match="close failed"):
        await connector.aclose()

    assert log[-2:] == ["close:second", "close:first"]


async def test_a_failed_setup_closes_the_mounts_already_open() -> None:
    log: list[str] = []
    connector = MultiConnector(_loader(_two_sources(log)))

    with pytest.raises(ConfigError, match="setup refused"):
        await connector.setup(
            _mounts(
                ("legal", "contracts", {"place": "first"}),
                ("inbox", "scans", {"place": "second", "fail_setup": True}),
            ),
            PluginDeps(),
        )

    assert log == ["setup:first", "setup:second", "close:second", "close:first"]
    assert await _uris(connector) == []


async def test_setup_again_replaces_the_mounts() -> None:
    log: list[str] = []
    connector = await _connector(log)

    await connector.setup(_mounts(("only", "scans", {"place": "again"})), PluginDeps())

    assert await _uris(connector) == ["only/a.txt", "only/deep/dir/c.txt"]
    assert log.count("close:/data/contracts") == 1
    assert log.count("close:/mnt/scans") == 1


async def test_an_invalid_inner_config_names_the_mount() -> None:
    connector = MultiConnector(_loader(_two_sources([])))

    with pytest.raises(ConfigError, match="mount 'legal': invalid plugin config"):
        await connector.setup(_mounts(("legal", "contracts", {"rooot": "/x"})), PluginDeps())


async def test_a_mount_must_be_a_connector_of_this_protocol() -> None:
    factories: Factories = {"not-a-connector": object, "old": lambda: _OldProtocol({}, [])}
    connector = MultiConnector(_loader(factories))

    with pytest.raises(ProtocolMismatch, match="does not implement connector"):
        await connector.setup(_mounts(("legal", "not-a-connector")), PluginDeps())
    with pytest.raises(ProtocolMismatch, match="connector@1"):
        await connector.setup(_mounts(("legal", "old")), PluginDeps())


async def test_multi_cannot_mount_itself() -> None:
    with pytest.raises(ConfigError, match="cannot mount itself"):
        await MultiConnector().setup(_mounts(("legal", "multi")), PluginDeps())


@pytest.mark.parametrize(
    "name", ["", ".hidden", "..", ".", "a/b", "/abs", "with space", "-dash", "a\\b"]
)
def test_a_mount_name_is_one_visible_uri_segment(name: str) -> None:
    with pytest.raises(ValidationError, match="one uri segment"):
        _mounts((name, "contracts"))


@pytest.mark.parametrize("name", ["legal", "2024", "scans_v2", "договоры", "a.b-c"])
def test_mount_names_that_are_accepted(name: str) -> None:
    assert _mounts((name, "contracts")).mounts[0].name == name


def test_refused_settings() -> None:
    with pytest.raises(ValidationError, match="duplicate mount name 'legal'"):
        _mounts(("legal", "contracts"), ("legal", "scans"))
    with pytest.raises(ValidationError, match="mounts"):
        MultiSettings.model_validate({"mounts": []})
    with pytest.raises(ValidationError, match="mounts"):
        MultiSettings.model_validate({})
    with pytest.raises(ValidationError, match="plugin"):
        MultiSettings.model_validate({"mounts": [{"name": "legal", "plugin": ""}]})
    with pytest.raises(ValidationError, match="root"):
        MultiSettings.model_validate({"mounts": [{"name": "legal", "plugin": "x", "root": "/"}]})


class _EntryPoint:
    def __init__(self, name: str, target: Callable[[], object] | None) -> None:
        self.name = name
        self._target = target

    def load(self) -> Callable[[], object]:
        if self._target is None:
            raise ImportError("No module named 'gone'")
        return self._target


async def test_mounts_are_found_by_entry_point(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without an injected loader the plugin name is an `ocrrag.connector` entry point."""
    asked: list[str] = []

    def entry_points(*, group: str) -> list[_EntryPoint]:
        asked.append(group)
        return [
            _EntryPoint("memory", lambda: _Memory({"a.txt": b"alpha"}, [])),
            _EntryPoint("broken", None),
        ]

    monkeypatch.setattr(multi.importlib.metadata, "entry_points", entry_points)
    connector = MultiConnector()

    await connector.setup(_mounts(("legal", "memory")), PluginDeps())
    assert await _uris(connector) == ["legal/a.txt"]
    assert asked == ["ocrrag.connector"]

    with pytest.raises(PluginNotFound, match=r"connector:absent not registered .*broken.*memory"):
        await connector.setup(_mounts(("legal", "absent")), PluginDeps())
    with pytest.raises(PluginLoadError, match=r"ocrrag\.connector:broken"):
        await connector.setup(_mounts(("legal", "broken")), PluginDeps())
