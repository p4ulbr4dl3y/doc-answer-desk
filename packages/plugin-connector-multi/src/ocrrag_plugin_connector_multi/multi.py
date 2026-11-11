"""Composite connector: several named connectors behind the one `connector` stage.

A pipeline has exactly one connector (ADR-0089). Reading from several places is a
question of addressing, not of composition: every mount gets a name, and a uri is
`<mount>/<the mounted connector's own uri>`. The mounted connectors are ordinary
`ocrrag.connector` plugins, found by entry point name, so this module knows none of them.
"""

from __future__ import annotations

import importlib.metadata
import re
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack
from typing import Any

import anyio
from ocrrag_core.errors import (
    ConfigError,
    PermanentError,
    PluginLoadError,
    PluginNotFound,
    ProtocolMismatch,
)
from ocrrag_core.ports import Connector, PluginDeps
from ocrrag_core.types import Capabilities, ConnectorInfo, RawDoc, SourceRef
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

ENTRY_POINT_GROUP = "ocrrag.connector"
SEPARATOR = "/"
# A mount name is the first segment of every uri it serves: one path segment, never
# hidden, never `.` or `..`, so a uri splits back into (mount, rest) without ambiguity.
_NAME_RE = re.compile(r"^\w[\w.-]*$")

# Name of a connector plugin -> a zero-argument factory for it.
Loader = Callable[[str], Callable[[], object]]


class MountSettings(BaseModel):
    """One mounted connector: its uri prefix, its plugin and that plugin's own config."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    plugin: str = Field(min_length=1)
    config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _name_is_one_segment(cls, value: str) -> str:
        if not _NAME_RE.match(value):
            raise ValueError(
                "a mount name is one uri segment: letters, digits, '_', '.', '-', "
                "starting with a letter, digit or '_'"
            )
        return value


class MultiSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mounts: tuple[MountSettings, ...] = Field(min_length=1)

    @field_validator("mounts")
    @classmethod
    def _names_are_unique(cls, value: tuple[MountSettings, ...]) -> tuple[MountSettings, ...]:
        seen: set[str] = set()
        for mount in value:
            if mount.name in seen:
                raise ValueError(f"duplicate mount name {mount.name!r}")
            seen.add(mount.name)
        return value


def _entry_point_loader(plugin: str) -> Callable[[], object]:
    """The registry is core machinery a plugin may not import; entry points are public."""
    known = {ep.name: ep for ep in importlib.metadata.entry_points(group=ENTRY_POINT_GROUP)}
    entry_point = known.get(plugin)
    if entry_point is None:
        raise PluginNotFound(f"connector:{plugin} not registered (have: {tuple(sorted(known))})")
    try:
        return entry_point.load()
    except (ImportError, AttributeError) as exc:
        raise PluginLoadError(f"{ENTRY_POINT_GROUP}:{plugin}: {exc}") from exc


class MultiConnector:
    """Serves every mounted connector; uris are `<mount>/<inner uri>`."""

    name = "multi"
    protocol_version = "connector@2"
    settings_model = MultiSettings
    capabilities = Capabilities()

    def __init__(self, loader: Loader | None = None) -> None:
        self._loader: Loader = loader or _entry_point_loader
        self._mounts: dict[str, Connector] = {}
        self._stack = AsyncExitStack()

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        settings = MultiSettings.model_validate(config)
        await self.aclose()
        try:
            for mount in settings.mounts:
                await self._mount(mount, deps)
        except BaseException:
            # A half-built composite must not keep the mounts that did open; shielded,
            # because the reason for unwinding may itself be a cancellation.
            with anyio.CancelScope(shield=True):
                await self.aclose()
            raise

    async def aclose(self) -> None:
        """Closes every mount, last opened first; a failing one does not strand the rest."""
        self._mounts = {}
        stack, self._stack = self._stack, AsyncExitStack()
        await stack.aclose()

    def describe(self) -> ConnectorInfo:
        location = "; ".join(
            f"{name}={inner.describe().location}" for name, inner in self._mounts.items()
        )
        return ConnectorInfo(name=self.name, location=location)

    async def discover(self) -> AsyncIterator[SourceRef]:
        """Every mount in config order. An unreachable mount fails the whole discovery:

        skipping it would report all of its indexed documents as missing.
        """
        for name, inner in self._mounts.items():
            async for ref in inner.discover():
                if not ref.uri:
                    raise ConfigError(f"mount {name!r} returned a source without a uri")
                yield ref.model_copy(update={"uri": f"{name}{SEPARATOR}{ref.uri}"})

    async def fetch(self, ref: SourceRef) -> RawDoc:
        name, separator, inner_uri = ref.uri.partition(SEPARATOR)
        inner = self._mounts.get(name)
        if inner is None or not separator or not inner_uri:
            # Not a ConfigError: a uri indexed under a mount that was later removed is a
            # source that is gone, the same as a deleted file.
            raise PermanentError(f"no mount serves the uri: {ref.uri}")
        raw = await inner.fetch(ref.model_copy(update={"uri": inner_uri}))
        return raw.model_copy(update={"uri": ref.uri})

    # --- internals ---------------------------------------------------------

    async def _mount(self, mount: MountSettings, deps: PluginDeps) -> None:
        inner = self._create(mount)
        try:
            inner_config = inner.settings_model.model_validate(mount.config)
        except ValidationError as exc:
            raise ConfigError(f"mount {mount.name!r}: invalid plugin config: {exc}") from exc
        # Registered before setup(): a connector whose setup raised halfway may hold a
        # handle, and closing is the only way to release it.
        self._stack.push_async_callback(inner.aclose)
        await inner.setup(inner_config, deps)
        self._mounts[mount.name] = inner

    def _create(self, mount: MountSettings) -> Connector:
        if mount.plugin == self.name:
            raise ConfigError(f"mount {mount.name!r}: a multi connector cannot mount itself")
        inner = self._loader(mount.plugin)()
        if not isinstance(inner, Connector):
            raise ProtocolMismatch(
                f"mount {mount.name!r}: plugin {mount.plugin!r} does not implement connector"
            )
        if inner.protocol_version != self.protocol_version:
            raise ProtocolMismatch(
                f"mount {mount.name!r}: plugin {mount.plugin!r} speaks "
                f"{inner.protocol_version}, this connector mounts {self.protocol_version}"
            )
        return inner


__all__ = ["MountSettings", "MultiConnector", "MultiSettings"]
