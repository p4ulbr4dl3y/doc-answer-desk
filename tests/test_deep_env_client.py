"""One client is one session, because the server's duplicate detection belongs to a session.

The plugin keeps its search cache inside a single `answer()` call. When the stand's server kept
one dict for the whole process, a second question - and a second model - got the duplicate line
instead of fragments, and a session that had shown nothing was told "the results are above". The
symptom was a stand where every model after the first refused everything.
"""

from __future__ import annotations

import io
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "labs"))

import pytest
from deep_env_client import Env


class Captured(io.BytesIO):
    """Stands in for the HTTP response: the test only needs the request body."""

    def __enter__(self) -> Captured:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def send(monkeypatch, env: Env, queries: list[str]) -> dict:
    sent: dict = {}

    def fake_urlopen(request, timeout=None):
        sent.update(json.loads(request.data))
        body = {"text": "Новых фрагментов: 1", "hits": [], "fresh": 1, "repeats": 0, "seconds": 0.1}
        return Captured(json.dumps(body).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    env.call(queries, anchor=queries[0])
    return sent


def test_every_client_carries_its_own_session(monkeypatch) -> None:
    first = Env("http://127.0.0.1:9", "token")
    second = Env("http://127.0.0.1:9", "token")
    left = send(monkeypatch, first, ["Калмыкия март 2025"])
    right = send(monkeypatch, second, ["Калмыкия март 2025"])
    assert left["session"]
    assert right["session"]
    # Same question, two clients: the server must not answer the second with the first's window.
    assert left["session"] != right["session"]


def test_a_client_keeps_one_session_across_calls(monkeypatch) -> None:
    """A repeat inside one conversation has to be recognised as a repeat - that is the lesson."""
    env = Env("http://127.0.0.1:9", "token")
    first = send(monkeypatch, env, ["ИЖК август 2025"])
    second = send(monkeypatch, env, ["ИЖК сентябрь 2025"])
    assert first["session"] == second["session"]


def test_a_server_error_carries_the_servers_own_words(monkeypatch) -> None:
    """A bare "HTTP Error 500" once sent a whole stand run to the wrong suspect.

    The server puts the cause in the body (`{"error": "TransientError: llamacpp: rerank ..."}`),
    and the client threw it away. The type must stay `HTTPError`, because `call()` retries 5xx by
    looking at the code, not at the class of the message.
    """
    import urllib.error

    def fake_urlopen(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url,
            500,
            "Internal Server Error",
            {},
            io.BytesIO(json.dumps({"error": "TransientError: rerank transport"}).encode()),
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    env = Env("http://127.0.0.1:9", "token")
    with pytest.raises(urllib.error.HTTPError) as raised:
        env._request("/tool_call", {"queries": ["a"]})
    assert raised.value.code == 500
    assert "rerank transport" in str(raised.value)
