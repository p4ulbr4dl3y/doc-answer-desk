"""The API trusts forwarded metadata only from named proxy networks."""

from __future__ import annotations

import ipaddress
import logging
from pathlib import Path

import pytest
from ocrrag_api.app import create_app
from ocrrag_api.auth import AuthMode, AuthSettings
from ocrrag_api.edge import EdgeSettings, _warned, edge_middleware
from ocrrag_core import ConfigError


def _edge(*values: str) -> EdgeSettings:
    return EdgeSettings.from_env({"OCRAG_TRUSTED_PROXIES": ",".join(values)})


def test_bare_proxy_address_is_one_host_and_cidr_is_a_network() -> None:
    edge = _edge("10.0.0.7", "172.16.0.0/12", "2001:db8::/32")
    assert edge.trusts(ipaddress.ip_address("10.0.0.7"))
    assert not edge.trusts(ipaddress.ip_address("10.0.0.8"))
    assert edge.trusts(ipaddress.ip_address("172.16.5.4"))
    assert edge.trusts(ipaddress.ip_address("2001:db8::1"))


def test_invalid_proxy_address_fails_configuration() -> None:
    with pytest.raises(ConfigError, match="OCRAG_TRUSTED_PROXIES"):
        EdgeSettings.from_env({"OCRAG_TRUSTED_PROXIES": "not-an-address"})


def test_exposed_token_app_requires_named_proxies() -> None:
    with pytest.raises(ConfigError, match="OCRAG_TRUSTED_PROXIES"):
        EdgeSettings().check_exposure("0.0.0.0", token_mode=True)


def test_loopback_and_auth_off_do_not_require_proxy_setting() -> None:
    EdgeSettings().check_exposure("127.0.0.1", token_mode=True)
    EdgeSettings().check_exposure("0.0.0.0", token_mode=False)


def test_forwarded_chain_is_walked_right_to_left() -> None:
    edge = _edge("10.0.0.0/8", "172.16.0.0/12")
    assert (
        edge.caller_address(("172.16.5.4", 8000), "203.0.113.9, 10.0.0.5, 172.16.1.2")
        == "203.0.113.9"
    )


def test_untrusted_peer_cannot_choose_client_address() -> None:
    edge = _edge("10.0.0.0/8")
    scope = {
        "type": "http",
        "client": ("203.0.113.7", 1234),
        "scheme": "http",
        "headers": [(b"x-forwarded-for", b"198.51.100.9"), (b"x-forwarded-proto", b"https")],
    }
    edge.apply(scope)  # type: ignore[arg-type]
    assert scope["client"] == ("203.0.113.7", 1234)
    assert scope["scheme"] == "http"


def test_trusted_peer_can_set_client_and_scheme() -> None:
    edge = _edge("10.0.0.0/8", "172.16.0.0/12")
    scope = {
        "type": "http",
        "client": ("172.16.5.4", 1234),
        "scheme": "http",
        "headers": [
            (b"x-forwarded-for", b"203.0.113.9, 10.0.0.5"),
            (b"x-forwarded-proto", b"https"),
        ],
    }
    edge.apply(scope)  # type: ignore[arg-type]
    assert scope["client"] == ("203.0.113.9", 1234)
    assert scope["scheme"] == "https"


def test_ipv4_mapped_ipv6_normalizes_to_ipv4() -> None:
    edge = _edge("10.0.0.0/8")
    assert edge.caller_address(("::ffff:10.0.0.7", 1234), None) == "10.0.0.7"


def test_untrusted_private_peer_warns_once(caplog: pytest.LogCaptureFixture) -> None:
    address = "192.168.240.17"
    _warned.discard(address)
    edge = EdgeSettings()
    scope = {"type": "http", "client": (address, 1234), "scheme": "http", "headers": []}
    with caplog.at_level(logging.WARNING, logger="ocrrag_api.edge"):
        edge.apply(scope)  # type: ignore[arg-type]
        edge.apply(scope)  # type: ignore[arg-type]
    warnings = [record for record in caplog.records if address in record.message]
    assert len(warnings) == 1
    assert "OCRAG_TRUSTED_PROXIES" in warnings[0].message


def test_edge_middleware_applies_policy_before_app() -> None:
    edge = _edge("10.0.0.0/8")
    observed: list[tuple[object, object]] = []

    async def app(scope, receive, send):
        observed.append((scope["client"], scope["scheme"]))

    middleware = edge_middleware(edge)(app)
    scope = {
        "type": "http",
        "client": ("10.0.0.7", 1234),
        "scheme": "http",
        "headers": [(b"x-forwarded-for", b"203.0.113.9"), (b"x-forwarded-proto", b"https")],
    }

    async def unused_receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def unused_send(message):
        raise AssertionError(f"unexpected message: {message}")

    import anyio

    anyio.run(middleware, scope, unused_receive, unused_send)
    assert observed == [(("203.0.113.9", 1234), "https")]


def test_exposed_app_refuses_start_without_proxy_setting(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("OCRAG_TRUSTED_PROXIES", raising=False)
    with pytest.raises(ConfigError, match="OCRAG_TRUSTED_PROXIES"):
        create_app(
            spec_path=tmp_path / "pipeline.yaml",
            auth=AuthSettings(mode=AuthMode.token, tokens_file=tmp_path / "tokens.txt"),
            host="0.0.0.0",
            edge=EdgeSettings.from_env({}),
        )
