"""The shipped nginx edge serves an explicit, hash-pinned browser policy."""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONF = ROOT / "apps/web/nginx.conf"
HTML = ROOT / "apps/web/index.html"


def test_edge_serves_csp_for_document_and_assets() -> None:
    conf = CONF.read_text(encoding="utf-8")
    csp = re.search(r'^\s*add_header Content-Security-Policy "([^"]+)" always;', conf, re.M)
    assert csp, "the SPA response must carry a CSP"
    policy = csp.group(1)
    for directive in (
        "default-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ):
        assert directive in policy
    script_src = re.search(r"(?:^|;\s*)script-src ([^;]+)", policy)
    assert script_src
    assert "'unsafe-inline'" not in script_src.group(1)
    # React uses dynamic layout/measurement style attributes; CSP3 allows those without
    # weakening script-src or allowing inline <style> blocks.
    assert "style-src-attr 'unsafe-inline'" in policy

    html = HTML.read_text(encoding="utf-8")
    scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S)
    assert len(scripts) == 1
    digest = base64.b64encode(hashlib.sha256(scripts[0].encode()).digest()).decode()
    assert f"'sha256-{digest}'" in script_src.group(1)
    assert conf.count(f"'sha256-{digest}'") == 2  # document + /assets/ policy

    assets = re.search(r"location /assets/ \{(.*?)\n    \}", conf, re.S)
    assert assets, "asset location's add_header replaces server-level inheritance"
    for header in (
        "Content-Security-Policy",
        "X-Frame-Options",
        "X-Content-Type-Options",
        "Referrer-Policy",
        "Permissions-Policy",
    ):
        assert re.search(rf"^\s*add_header {header} ", assets.group(1), re.M)


def test_edge_sets_security_headers_and_tls_adds_hsts() -> None:
    conf = CONF.read_text(encoding="utf-8")
    for header in (
        "X-Frame-Options DENY",
        "X-Content-Type-Options nosniff",
        "Referrer-Policy no-referrer",
        "Permissions-Policy",
    ):
        assert header in conf
    assert re.search(r"^\s*#.*Strict-Transport-Security", conf, re.M)
    caddy = (ROOT / "deploy/Caddyfile").read_text(encoding="utf-8")
    assert "Strict-Transport-Security" in caddy


def test_failed_login_and_api_requests_are_limited_at_edge() -> None:
    conf = CONF.read_text(encoding="utf-8")
    assert re.search(r'^\s*map "\$request_method:\$spa_wanted" \$auth_limit_key \{', conf, re.M)
    assert '"~^POST:0$" $binary_remote_addr' in conf
    assert re.search(r"^\s*limit_req_zone \$auth_limit_key zone=\S+ rate=\S+;", conf, re.M)
    assert re.search(r"^\s*limit_req_zone \$api_limit_key zone=\S+ rate=\S+;", conf, re.M)
    assert re.search(r"^\s*limit_req zone=\S+ burst=\d+ nodelay;", conf, re.M)
    assert re.search(r"^\s*limit_req_status 429;", conf, re.M)
    assert re.search(r"^\s*limit_conn_zone \$api_limit_key zone=\S+;", conf, re.M)
    assert re.search(r"^\s*limit_conn \S+ \d+;", conf, re.M)
    assert re.search(r"^\s*limit_conn_status 429;", conf, re.M)
    assert re.search(r"^\s*set_real_ip_from 172\.31\.240\.0/24;", conf, re.M)
    assert re.search(r"^\s*real_ip_recursive on;", conf, re.M)
