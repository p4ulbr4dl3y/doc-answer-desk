"""Plugin registry: entry-point loading plus explicit registration for tests and builtins."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Final, cast

if TYPE_CHECKING:
    from .spec import PipelineSpec

from .conformance.plugin import settings_model_error
from .errors import ConfigError, PluginLoadError, PluginNotFound, ProtocolMismatch
from .ports import PORTS, PROTOCOL_MAJOR, Plugin
from .types import Capabilities

Factory = Callable[[], Plugin]

_ENTRY_POINT_GROUPS: Final[dict[str, str]] = {port: f"ocrrag.{port}" for port in PORTS}
_VERSION_RE = re.compile(r"^(?P<port>[a-z]+)@(?P<major>\d+)$")
_REQUIRED_MEMBERS = (
    "name",
    "protocol_version",
    "settings_model",
    "capabilities",
    "setup",
    "aclose",
)


class Registry:
    def __init__(self) -> None:
        self._items: dict[str, dict[str, Factory]] = {port: {} for port in PORTS}

    # --- registration ------------------------------------------------------

    def register(self, port: str, name: str, factory: Factory) -> None:
        self._bucket(port)[name] = factory

    def register_instance(self, port: str, plugin: Plugin) -> None:
        self.register(port, plugin.name, lambda: plugin)

    def load(self, allow: Mapping[str, Collection[str]] | None = None) -> int:
        """Load every plugin advertised via entry points. Returns count of loaded plugins.

        When `allow` maps ports to plugin names (taken from the pipeline spec),
        entry points not named there are skipped without executing their code:
        an installed-but-unlisted distribution must not run at startup (F-17).
        """
        loaded = 0
        for port, group in _ENTRY_POINT_GROUPS.items():
            allowed = None if allow is None else set(allow.get(port, ()))
            for ep in entry_points(group=group):
                if allowed is not None and ep.name not in allowed:
                    continue
                try:
                    factory = ep.load()
                except Exception as exc:
                    raise PluginLoadError(f"{group}:{ep.name}: {exc}") from exc
                self.register(port, ep.name, factory)
                loaded += 1
        return loaded

    # --- lookups -----------------------------------------------------------

    def names(self, port: str) -> tuple[str, ...]:
        return tuple(sorted(self._bucket(port)))

    def create(self, port: str, name: str) -> Plugin:
        factory = self._bucket(port).get(name)
        if factory is None:
            raise PluginNotFound(f"{port}:{name} not registered (have: {self.names(port)})")
        try:
            plugin = factory()
        except Exception as exc:
            raise PluginLoadError(f"{port}:{name} factory failed: {exc}") from exc
        self.validate(port, plugin)
        return plugin

    def require_spec(self, spec: PipelineSpec) -> None:
        """Fail-closed allowlist: every enabled stage must name a registered plugin.

        Unknown (port, plugin) pairs raise ConfigError before anything runs: a typo
        in the spec — or a distribution that installed itself next to the app —
        refuses to start instead of loading whatever happens to be installed (F-17).
        Call at startup after load() and before Pipeline.build().
        """
        unknown = [
            f"{stage.port}:{stage.plugin}"
            for stage in spec.enabled_stages()
            if stage.plugin not in self._items.get(stage.port, {})
        ]
        if unknown:
            raise ConfigError(
                "unknown plugin(s) in spec, refusing to start "
                f"(not registered, have: {self._known_for(unknown)}): {', '.join(unknown)}"
            )

    def _known_for(self, unknown: list[str]) -> dict[str, tuple[str, ...]]:
        ports = {name.split(":", 1)[0] for name in unknown}
        return {port: self.names(port) for port in sorted(ports) if port in self._items}

    # --- validation --------------------------------------------------------

    def validate(self, port: str, plugin: Plugin) -> None:
        missing = [m for m in _REQUIRED_MEMBERS if not hasattr(plugin, m)]
        if missing:
            raise ProtocolMismatch(f"{port}:{plugin!r} misses {missing}")

        match = _VERSION_RE.match(plugin.protocol_version)
        if match is None:
            raise ProtocolMismatch(
                f"{port}:{plugin.name}: protocol_version={plugin.protocol_version!r}, "
                f"expected '<port>@N'"
            )
        declared = match["port"]
        if declared not in PORTS:
            raise ProtocolMismatch(f"{port}:{plugin.name}: declares unknown port {declared!r}")
        if not isinstance(plugin, PORTS[declared]):
            raise ProtocolMismatch(
                f"{port}:{plugin.name}: declares {declared} but does not implement it"
            )
        expected = PROTOCOL_MAJOR.get(declared, 1)
        if int(match["major"]) != expected:
            raise ProtocolMismatch(
                f"{port}:{plugin.name}: unsupported major version {plugin.protocol_version}, "
                f"this core implements {declared}@{expected}"
            )
        # Widen to `object` on purpose: entry points are third-party code, so the protocol
        # declaration is a promise, not a guarantee. Validate what actually arrived.
        problem = settings_model_error(cast(object, plugin.settings_model))
        if problem is not None:
            raise ProtocolMismatch(f"{port}:{plugin.name}: {problem}")
        capabilities = cast(object, plugin.capabilities)
        if not isinstance(capabilities, Capabilities):
            raise ProtocolMismatch(f"{port}:{plugin.name}: capabilities must be Capabilities")
        if not isinstance(plugin, PORTS[port]):
            raise ProtocolMismatch(f"{port}:{plugin.name}: does not implement {port} methods")

    def _bucket(self, port: str) -> dict[str, Factory]:
        if port not in self._items:
            raise PluginNotFound(f"unknown port {port!r}, known: {sorted(self._items)}")
        return self._items[port]


def registry_with(factories: Mapping[str, Mapping[str, Factory]]) -> Registry:
    """Test helper: {'ocr': {'fake': FakeOcr}} -> populated Registry."""
    reg = Registry()
    for port, items in factories.items():
        for name, factory in items.items():
            reg.register(port, name, factory)
    return reg
