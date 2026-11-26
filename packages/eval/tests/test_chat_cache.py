"""Chat cache: the same prompt asks the upstream once, a changed prompt asks again."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
from ocrrag_eval import ChatCacheTransport, chat_key


async def test_chat_cache_replays_one_exact_request(tmp_path: Path) -> None:
    calls: list[bytes] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        calls.append(request.content)
        body = json.dumps(
            {"choices": [{"message": {"content": f"reply {len(calls)}"}}]},
            ensure_ascii=False,
        ).encode()
        return httpx.Response(200, headers={"content-type": "application/json"}, content=body)

    cache = ChatCacheTransport(tmp_path / "chat.sqlite", inner=httpx.MockTransport(upstream))
    async with httpx.AsyncClient(transport=cache, base_url="http://llm.test/v1") as client:
        body = {"model": "gemma", "messages": [{"role": "user", "content": "привет"}]}
        first = await client.post("/chat/completions", json=body)
        second = await client.post("/chat/completions", json=body)
        changed = await client.post(
            "/chat/completions", json={**body, "messages": [{"role": "user", "content": "пока"}]}
        )

    assert len(calls) == 2
    assert first.json() == second.json() == {"choices": [{"message": {"content": "reply 1"}}]}
    assert changed.json()["choices"][0]["message"]["content"] == "reply 2"
    assert second.headers["x-eval-cache"] == "hit"
    assert changed.headers["x-eval-cache"] == "miss"
    assert cache.stats.calls == 3
    assert cache.stats.hits == 1
    assert cache.stats.misses == 2


async def test_chat_cache_does_not_replay_errors(tmp_path: Path) -> None:
    calls = 0

    def upstream(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, content=b"tunnel down")

    cache = ChatCacheTransport(tmp_path / "chat.sqlite", inner=httpx.MockTransport(upstream))
    async with httpx.AsyncClient(transport=cache, base_url="http://llm.test/v1") as client:
        body = {"model": "gemma", "messages": [{"role": "user", "content": "привет"}]}
        assert (await client.post("/chat/completions", json=body)).status_code == 503
        assert (await client.post("/chat/completions", json=body)).status_code == 503

    assert calls == 2


def test_chat_key_ignores_json_formatting_and_keeps_url() -> None:
    one = chat_key("http://llm.test/v1/chat/completions", b'{"b": 1, "a": 2}')
    two = chat_key("http://llm.test/v1/chat/completions", b'{"a":2,"b":1}')
    other = chat_key("http://other.test/v1/chat/completions", b'{"a":2,"b":1}')
    assert one == two
    assert one != other


async def test_chat_cache_survives_reopen(tmp_path: Path) -> None:
    calls = 0

    def upstream(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    path = tmp_path / "chat.sqlite"
    first = ChatCacheTransport(path, inner=httpx.MockTransport(upstream))
    async with httpx.AsyncClient(transport=first, base_url="http://llm.test/v1") as client:
        assert (await client.post("/chat/completions", json={"q": "one"})).status_code == 200
    await first.aclose()
    await first.aclose()

    second = ChatCacheTransport(path, inner=httpx.MockTransport(upstream))
    async with httpx.AsyncClient(transport=second, base_url="http://llm.test/v1") as client:
        response = await client.post("/chat/completions", json={"q": "one"})
    await second.aclose()

    assert calls == 1
    assert response.headers["x-eval-cache"] == "hit"
    assert second.stats.hits == 1
