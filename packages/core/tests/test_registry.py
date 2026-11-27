"""Registry: capability checks, protocol versions, explicit failures."""

from __future__ import annotations

import pytest
from ocrrag_core import (
    ConfigError,
    Pipeline,
    PluginNotFound,
    ProtocolMismatch,
    Registry,
    StageRef,
    registry_with,
)
from ocrrag_core.testing import FakeOcr, FakeStore
from pydantic import BaseModel, ConfigDict


class BadVersion(FakeOcr):
    protocol_version = "ocr@3"


class OldStore(FakeStore):
    """A store that predates the current contract: the core must reject it, not limp along."""

    protocol_version = "store@1"


class WrongPort(FakeOcr):
    protocol_version = "chunker@3"


class MissingCaps(FakeOcr):
    capabilities = None  # type: ignore[assignment]


class NotAModel(FakeOcr):
    settings_model = dict  # type: ignore[assignment]


class UnfrozenSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LooseSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="allow")


class UnfrozenOcr(FakeOcr):
    settings_model = UnfrozenSettings


class LooseOcr(FakeOcr):
    settings_model = LooseSettings


def test_register_and_create():
    reg = registry_with({"ocr": {"fake": FakeOcr}})
    assert reg.names("ocr") == ("fake",)
    assert isinstance(reg.create("ocr", "fake"), FakeOcr)


def test_unknown_plugin_is_reported():
    reg = registry_with({"ocr": {"fake": FakeOcr}})
    with pytest.raises(PluginNotFound, match="ocr:missing"):
        reg.create("ocr", "missing")


def test_unknown_port_is_reported():
    reg = Registry()
    with pytest.raises(PluginNotFound, match="unknown port"):
        reg.create("nope", "x")


def test_major_version_bump_is_rejected():
    reg = registry_with({"ocr": {"bad": BadVersion}})
    with pytest.raises(ProtocolMismatch, match="major"):
        reg.create("ocr", "bad")


def test_the_store_major_is_ten():
    reg = registry_with({"store": {"old": OldStore}})
    with pytest.raises(ProtocolMismatch, match="store@10"):
        reg.create("store", "old")


def test_declared_port_must_be_implemented():
    reg = registry_with({"ocr": {"wrong": WrongPort}})
    with pytest.raises(ProtocolMismatch, match="declares chunker"):
        reg.create("ocr", "wrong")


def test_missing_capabilities_is_rejected():
    reg = registry_with({"ocr": {"bad": MissingCaps}})
    with pytest.raises(ProtocolMismatch, match="capabilities"):
        reg.create("ocr", "bad")


def test_settings_model_must_be_pydantic():
    reg = registry_with({"ocr": {"bad": NotAModel}})
    with pytest.raises(ProtocolMismatch, match="settings_model"):
        reg.create("ocr", "bad")


def test_settings_model_must_be_frozen_and_forbid_extra():
    for plugin, message in ((UnfrozenOcr, "frozen"), (LooseOcr, 'extra="forbid"')):
        reg = registry_with({"ocr": {"bad": plugin}})
        with pytest.raises(ProtocolMismatch, match=message):
            reg.create("ocr", "bad")


def test_load_entry_points_returns_count():
    assert isinstance(Registry().load(), int)


def test_load_with_empty_allowlist_loads_nothing():
    assert Registry().load(allow={}) == 0


def test_unknown_plugin_in_spec_is_config_error():
    """Plan test 23 (F-17): unknown plugin name in the spec -> ConfigError."""
    from helpers import make_spec

    good = make_spec()
    full = registry_with({port: {"fake": FakeOcr} for port in good.ports()})
    full.require_spec(good)
    bad = good.model_copy(
        update={
            "stages": tuple(
                StageRef(port=stage.port, plugin="ghost", config=stage.config)
                if stage.port == "ocr"
                else stage
                for stage in good.stages
            )
        }
    )
    with pytest.raises(ConfigError, match="ocr:ghost"):
        full.require_spec(bad)


def test_unknown_port_in_spec_is_config_error():
    from helpers import make_spec

    reg = registry_with({"ocr": {"fake": FakeOcr}})
    bad = make_spec().model_copy(update={"stages": (StageRef(port="nope", plugin="x"),)})
    with pytest.raises(ConfigError, match="nope:x"):
        reg.require_spec(bad)


async def test_build_reports_missing_plugin_name():
    class Empty(Registry):
        pass

    reg = Empty()
    reg.register("ocr", "fake", FakeOcr)
    from helpers import make_spec

    pipeline_spec = make_spec()
    with pytest.raises(PluginNotFound):
        await Pipeline.build(pipeline_spec, reg)


def test_store_implements_both_ports():
    """One object, two ports: store also satisfies lexical without a second registration."""
    store = FakeStore()
    reg = Registry()
    reg.register_instance("store", store)
    reg.register_instance("lexical", store)
    assert isinstance(reg.create("lexical", "fake"), FakeStore)
