"""The edge answers its own refusals in Russian, in the shape each caller can read.

nginx draws two pages of its own — `502 Bad Gateway`, `429 Too Many Requests` — and both
used to reach the reader in English, from a product whose every other word is Russian.
The pages now live in `apps/web/public` (they ship inside the SPA build) and the API
callers get the same facts in the envelope `lib/errors.ts` parses. What is checked here is
the pair a reviewer cannot see in a screenshot: the mapping, the language, and the fact that
the JSON blocks do not quietly drop the server's security headers.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONF = ROOT / "apps" / "web" / "nginx.conf"
PUBLIC = ROOT / "apps" / "web" / "public"
PAGES = ("50x.html", "busy.html")
CYRILLIC = re.compile(r"[А-Яа-яЁё]")
LATIN = re.compile(r"[A-Za-z]")


def api_location(conf: str) -> str:
    """The block that proxies to the API, without the rest of the server."""
    start = conf.index("location ~ ")
    end = conf.index("\n    location ", start)
    return conf[start:end]


def named_location(conf: str, name: str) -> str:
    body = re.search(rf"location @{name} \{{(.*?)\n    \}}", conf, re.S)
    assert body, f"the edge must name a @{name} location for non-navigation callers"
    return body.group(1)


def test_edge_maps_its_own_failures_to_its_own_pages() -> None:
    conf = CONF.read_text(encoding="utf-8")
    # A navigation meets a page; nothing else in this server generates these statuses.
    assert re.search(r"^\s*error_page 429 /busy\.html;", conf, re.M)
    assert re.search(r"^\s*error_page 500 502 503 504 /50x\.html;", conf, re.M)
    # The API keeps answering in JSON: an XHR cannot render a page.
    api = api_location(conf)
    assert re.search(r"^\s*error_page 429 = @edge_busy;", api, re.M)
    assert re.search(r"^\s*error_page 500 502 503 504 =503 @edge_down;", api, re.M)


def test_mapped_pages_are_internal_and_shipped_with_the_bundle() -> None:
    conf = CONF.read_text(encoding="utf-8")
    for page in PAGES:
        assert (PUBLIC / page).is_file(), f"{page} must be in the build, or the edge 404s"
        assert re.search(rf"location = /{re.escape(page)} \{{\n\s*internal;", conf), (
            f"{page} is an error page, not a public path"
        )


def test_json_refusals_are_the_envelope_the_client_parses() -> None:
    conf = CONF.read_text(encoding="utf-8")
    codes = {"edge_busy": "RateLimited", "edge_down": "ServiceUnavailable"}
    for name, code in codes.items():
        block = named_location(conf, name)
        assert "default_type application/json;" in block
        returned = re.search(r"return (\d+) '(\{.*?\})';", block)
        assert returned, f"@{name} must return one envelope"
        payload = json.loads(returned.group(2))
        assert payload["error"]["code"] == code
        message = payload["error"]["message"]
        assert CYRILLIC.search(message)
        # The reader meets these words inside the app, where every other sentence is Russian.
        assert not LATIN.search(message)
        # `add_header` in a location stops inheritance: the server's CSP, nosniff and
        # frame-ancestors would silently disappear from exactly the answer nobody can test.
        assert "add_header" not in block


def test_pages_are_russian_and_bring_their_own_sheet() -> None:
    for page in PAGES:
        html = (PUBLIC / page).read_text(encoding="utf-8")
        assert 'lang="ru"' in html
        assert "<script" not in html.lower()
        # The edge's CSP allows `style-src 'self'` only, so the page links the sheet it ships.
        assert 'href="/error.css"' in html
        text = re.sub(r"<[^>]+>", " ", html)
        assert CYRILLIC.search(text)
        assert not LATIN.search(text), f"{page} must be readable without English"


def test_the_sheet_follows_the_room() -> None:
    css = (PUBLIC / "error.css").read_text(encoding="utf-8")
    assert "prefers-color-scheme: dark" in css
    # The bundle is not there to give the page its tokens; the paper is written down once.
    assert css.count("--paper:") == 2
