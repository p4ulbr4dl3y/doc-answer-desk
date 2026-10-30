"""Identity checks shared by every conformance suite."""

from __future__ import annotations

import re

from pydantic import BaseModel

from ..ports import PORTS, PROTOCOL_MAJOR, Plugin
from ..types import Capabilities

_VERSION_RE = re.compile(r"^(?P<port>[a-z]+)@(?P<major>\d+)$")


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

    assert isinstance(plugin.settings_model, type), "settings_model must be a type"
    assert issubclass(plugin.settings_model, BaseModel), (
        "settings_model must be a pydantic BaseModel subclass"
    )
    assert isinstance(plugin.capabilities, Capabilities), "capabilities must be Capabilities"
    assert isinstance(plugin, PORTS[port]), f"plugin does not implement {port} methods"
