"""Trust and normalize reverse-proxy metadata at the HTTP boundary (ADR-0074 §2).

Forwarded headers are caller input unless the socket peer belongs to an explicitly trusted
network. This module makes that decision once, before routing or authentication, and never
uses a forwarded address from an untrusted peer.
"""

from __future__ import annotations

import ipaddress
import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network
from typing import Final

from litestar.types import ASGIApp, Receive, Scope, Send
from ocrrag_core import ConfigError

TRUSTED_PROXIES_ENV: Final[str] = "OCRAG_TRUSTED_PROXIES"
LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"127.0.0.1", "::1", "localhost", ""})
Network = IPv4Network | IPv6Network
Address = IPv4Address | IPv6Address
log = logging.getLogger(__name__)
_warned: Final[set[str]] = set()


@dataclass(frozen=True, slots=True)
class EdgeSettings:
    """Explicit trust boundary for forwarded client address and scheme metadata."""

    trusted_proxies: tuple[Network, ...] = ()

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> EdgeSettings:
        """Parse comma-separated IPs/CIDRs; a bare IP means one host, never a subnet."""
        values = os.environ if env is None else env
        raw = values.get(TRUSTED_PROXIES_ENV, "")
        networks: list[Network] = []
        for item in raw.split(","):
            value = item.strip()
            if not value:
                continue
            try:
                if "/" in value:
                    network = ipaddress.ip_network(value, strict=False)
                else:
                    address = ipaddress.ip_address(value)
                    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
                        address = address.ipv4_mapped
                    suffix = "32" if address.version == 4 else "128"
                    network = ipaddress.ip_network(f"{address}/{suffix}")
            except ValueError as exc:
                raise ConfigError(f"{TRUSTED_PROXIES_ENV} contains an invalid IP/CIDR") from exc
            networks.append(network)
        return cls(tuple(networks))

    def trusts(self, address: Address) -> bool:
        """Whether an IP address is in one of the configured proxy networks."""
        return any(
            address.version == net.version and address in net for net in self.trusted_proxies
        )

    def check_exposure(self, host: str, *, token_mode: bool) -> None:
        """Do not expose token-authenticated service without an explicit proxy trust list."""
        if token_mode and host.strip().lower() not in LOOPBACK_HOSTS and not self.trusted_proxies:
            raise ConfigError(
                f"{TRUSTED_PROXIES_ENV} is required when token-authenticated API binds to {host!r}"
            )

    def caller_address(self, peer: tuple[str, int] | None, forwarded_for: str | None) -> str | None:
        """Resolve the client address from a trusted proxy chain, or use the socket peer."""
        peer_address = _parse(peer[0]) if peer else None
        if peer_address is None:
            return None
        if not self.trusts(peer_address) or not forwarded_for:
            return str(peer_address)
        chain = [_parse(part.strip()) for part in forwarded_for.split(",")]
        addresses = [address for address in chain if address is not None]
        # The nearest proxy is on the right. Walk toward the caller until the first address
        # outside our proxy networks; anything to its left can be forged by that caller.
        for address in reversed(addresses):
            if not self.trusts(address):
                return str(address)
        return str(addresses[0]) if addresses else str(peer_address)

    def apply(self, scope: Scope) -> None:
        """Rewrite ASGI client and scheme only when the socket peer is trusted."""
        client = scope.get("client")
        if not client:
            return
        peer = (client[0], client[1])
        peer_address = _parse(peer[0])
        if peer_address is None:
            return
        if not self.trusts(peer_address):
            _warn_once_about_an_unnamed_proxy(peer_address)
            return
        headers = {key.lower(): value for key, value in scope.get("headers", ())}
        forwarded_for = _decode_header(headers.get(b"x-forwarded-for"))
        address = self.caller_address(peer, forwarded_for)
        if address is not None:
            scope["client"] = (address, client[1])
        forwarded_proto = _decode_header(headers.get(b"x-forwarded-proto"))
        if forwarded_proto:
            candidate = forwarded_proto.split(",")[-1].strip().lower()
            if candidate in {"http", "https"}:
                scope["scheme"] = candidate


def edge_middleware(settings: EdgeSettings) -> Callable[[ASGIApp], ASGIApp]:
    """Apply the edge trust policy to each HTTP scope before application middleware."""

    def wrap(app: ASGIApp) -> ASGIApp:
        async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] == "http":
                settings.apply(scope)
            await app(scope, receive, send)

        return middleware

    return wrap


def _warn_once_about_an_unnamed_proxy(address: Address) -> None:
    """Log one actionable warning per private peer rather than trusting it implicitly."""
    text = str(address)
    if address.is_private and text not in _warned:
        _warned.add(text)
        log.warning(
            "private proxy peer %s is not in %s; forwarded headers are ignored",
            text,
            TRUSTED_PROXIES_ENV,
        )


def _parse(value: str) -> Address | None:
    if value in {"testclient", "localhost"}:
        return ipaddress.ip_address("127.0.0.1")
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _decode_header(value: bytes | None) -> str | None:
    return value.decode("latin-1") if value else None


__all__ = ["LOOPBACK_HOSTS", "TRUSTED_PROXIES_ENV", "EdgeSettings", "edge_middleware"]
