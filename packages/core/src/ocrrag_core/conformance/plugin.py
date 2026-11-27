"""Identity checks shared by every conformance suite."""

from __future__ import annotations

import re

from pydantic import BaseModel

from ..ports import PORTS, PROTOCOL_MAJOR, Plugin
from ..types import Capabilities

_VERSION_RE = re.compile(r"^(?P<port>[a-z]+)@(?P<major>\d+)$")


def settings_model_error(settings_model: object) -> str | None:
    """Why `settings_model` breaks the plugin contract, or None when it is valid.

    Shared by the conformance suite and `Registry.validate`: a plugin cannot pass one
    and fail the other. The contract requires `frozen=True` and `extra="forbid"` so a
    typo in a config key fails loudly instead of being silently accepted.
    """
    if not (isinstance(settings_model, type) and issubclass(settings_model, BaseModel)):
        return "settings_model must be a pydantic BaseModel subclass"
    config = settings_model.model_config
    if config.get("frozen") is not True:
        return "settings_model must set model_config frozen=True"
    if config.get("extra") != "forbid":
        return 'settings_model must set model_config extra="forbid"'
    return None


def check_plugin_identity(port: str, plugin: Plugin) -> None:
    assert port in PORTS, f"unknown port {port!r}"
    assert isinstance(plugin.name, str), "name must be a str"
    assert plugin.name, "name must be non-empty"

    match = _VERSION_RE.match(plugin.protocol_version)
    assert match is not None, (
        f"protocol_version {plugin.protocol_version!r} must look like '<port>@N'"
    )
    declared = match["port"]
    assert declared in PORTS, f"protocol_version declares unknown port {declared!r}"
    assert isinstance(plugin, PORTS[declared]), f"declares {declared} but does not implement it"
    expected = PROTOCOL_MAJOR.get(declared, 1)
    assert int(match["major"]) == expected, (
        f"unsupported protocol major: {plugin.protocol_version}, "
        f"this core implements {declared}@{expected}"
    )

    problem = settings_model_error(plugin.settings_model)
    assert problem is None, problem
    assert isinstance(plugin.capabilities, Capabilities), "capabilities must be Capabilities"
    assert isinstance(plugin, PORTS[port]), f"plugin does not implement {port} methods"
