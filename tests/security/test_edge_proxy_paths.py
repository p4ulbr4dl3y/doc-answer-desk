"""Every API route is reachable through the edge, and nothing else is proxied (F-26).

The production nginx and the development Vite proxy each carry a hand-written list of the
first path segments the API owns. A segment missing from that list does not answer 404: the
request falls through to the SPA, and a `POST` to a static file is `405`. That is how
sign-in (`/v1/auth/refresh`), feedback and error reports were unreachable in production
while every test against the API itself stayed green. The list is checked against the
routers here, so a new resource cannot ship without its proxy rule.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from ocrrag_api.wiring import routers

ROOT = Path(__file__).resolve().parents[2]
NGINX = ROOT / "apps" / "web" / "nginx.conf"
VITE = ROOT / "apps" / "web" / "vite.config.ts"
# Screens the SPA owns: a fetch to one of these must never be forwarded to the API.
SPA_ONLY = (
    "/",
    "/chat",
    "/corpus",
    "/queue",
    "/quality",
    "/assets/index.js",
    "/media",
    "/authors",
    "/keyspace",
)


def _nginx_pattern() -> re.Pattern[str]:
    match = re.search(r"^\s*location ~ (\S+) \{$", NGINX.read_text(encoding="utf-8"), re.M)
    assert match, "nginx.conf must proxy the API through one regex location"
    return re.compile(match.group(1))


def _vite_pattern() -> re.Pattern[str]:
    match = re.search(r"const API_PATHS =\s*/(.+)/\n", VITE.read_text(encoding="utf-8"))
    assert match, "vite.config.ts must name the proxied paths in API_PATHS"
    return re.compile(match.group(1).replace("\\/", "/"))


def _api_paths() -> list[str]:
    """Each registered route with its parameters filled in, in both spellings."""
    paths = {
        re.sub(r"\{[^}]+\}", "x", route.path) for router in routers() for route in router.routes
    }
    assert paths, "the routers register no routes: this test would pass on an empty app"
    return sorted(paths)


PROXIES = (("nginx", _nginx_pattern), ("vite", _vite_pattern))


@pytest.mark.parametrize(("name", "pattern"), PROXIES)
def test_every_api_route_is_proxied(name: str, pattern) -> None:  # type: ignore[no-untyped-def]
    regex = pattern()
    missing = [path for path in _api_paths() if not regex.match(path)]
    assert not missing, f"{name} does not proxy: {missing}"


@pytest.mark.parametrize(("name", "pattern"), PROXIES)
def test_browser_sign_in_reaches_the_api(name: str, pattern) -> None:  # type: ignore[no-untyped-def]
    regex = pattern()
    for path in ("/v1/auth/csrf", "/v1/auth/refresh", "/v1/auth/logout"):
        assert regex.match(path), f"{name} sends {path} to the SPA: sign-in answers 405"


@pytest.mark.parametrize(("name", "pattern"), PROXIES)
def test_spa_paths_are_not_proxied(name: str, pattern) -> None:  # type: ignore[no-untyped-def]
    regex = pattern()
    leaked = [path for path in SPA_ONLY if regex.match(path)]
    assert not leaked, f"{name} forwards SPA paths to the API: {leaked}"


def test_both_proxies_name_the_same_segments() -> None:
    def segments(pattern: re.Pattern[str]) -> set[str]:
        groups = re.findall(r"\(([^()?]+\|[^()]+)\)", pattern.pattern)
        assert groups, pattern.pattern
        return set(max(groups, key=len).split("|"))

    assert segments(_nginx_pattern()) == segments(_vite_pattern())
