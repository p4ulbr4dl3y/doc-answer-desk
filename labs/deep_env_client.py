"""The client half of the served environment: one place that turns a tool call into text.

A GRPO reward and an eval must execute a search the same way, or the number the reward pays for
is not the number the eval reports. Both go through here, and this goes through the same HTTP
door the rollout host uses, so the three never drift apart.

The server owns the knobs (`search_k`, `max_hit_chars`, `max_tool_result_chars`); this client
never passes a window size down, because a client that can widen the window is a client that
can quietly train on a different environment than the one deployed.
"""

from __future__ import annotations

import json
import pathlib
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class Observation:
    """What the model would see. `text` is the only thing that enters a prompt."""

    text: str
    hits: tuple[dict, ...]
    fresh: int
    repeats: int
    seconds: float
    cached: bool
    duplicate: bool = False

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(hit["id"] for hit in self.hits)


class Env:
    """A thin, blocking client. Blocking on purpose: TRL calls the reward from one thread and a
    retry loop is easier to reason about than a pool that a rollout coroutine forgets to close."""

    def __init__(self, url: str, token: str, *, timeout: float = 600.0) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout
        # The server's duplicate detection lives inside a session, exactly as the plugin's does
        # inside one `answer()` call. One client is one session, so two models sharing a server
        # cannot answer each other's questions with "the results are above".
        self.session = uuid.uuid4().hex

    @classmethod
    def from_file(cls, url: str, token_file: str | pathlib.Path, **kwargs: float) -> Env:
        return cls(url, pathlib.Path(token_file).expanduser().read_text().strip(), **kwargs)

    def health(self) -> dict:
        return self._request("/health", None)

    def call(
        self,
        queries: list[str],
        *,
        seen_ids: list[str] | tuple[str, ...] = (),
        anchor: str = "",
        k: int | None = None,
        retries: int = 2,
    ) -> Observation:
        """One search. `retries` covers a restart of the server, not a bad query: the two are
        told apart by the status code, and only 5xx is retried."""
        body = {
            "queries": list(queries),
            "seen_ids": list(seen_ids),
            "anchor": anchor,
            "session": self.session,
        }
        if k is not None:
            body["k"] = int(k)
        last: Exception | None = None
        for attempt in range(retries + 1):
            try:
                payload = self._request("/tool_call", body)
                break
            except urllib.error.HTTPError as error:
                if error.code < 500 or attempt == retries:
                    raise
                last = error
            except (urllib.error.URLError, TimeoutError) as error:
                if attempt == retries:
                    raise
                last = error
        else:  # pragma: no cover - the loop always breaks or raises
            raise RuntimeError(f"unreachable: {last}")
        return Observation(
            text=payload["text"],
            hits=tuple(payload["hits"]),
            fresh=int(payload.get("fresh") or 0),
            repeats=int(payload.get("repeats") or 0),
            seconds=float(payload.get("seconds") or 0.0),
            cached=bool(payload.get("cached")),
            duplicate=bool(payload.get("duplicate")),
        )

    def _request(self, path: str, body: dict | None) -> dict:
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
        request = urllib.request.Request(
            f"{self.url}{path}",
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.token}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            # The server puts the cause in the body (`{"error": "ValueError: ..."}`), and a bare
            # "HTTP Error 500" sent a whole stand run to the wrong suspect. The type stays
            # `HTTPError`, because `call()` retries on 5xx by looking at the code.
            detail = (error.read() or b"").decode("utf-8", "replace")[:400]
            error.msg = f"{error.msg}: {detail}"
            raise


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:9101")
    parser.add_argument("--token-file", required=True)
    parser.add_argument("queries", nargs="+")
    parser.add_argument("--anchor", default="")
    args = parser.parse_args()

    env = Env.from_file(args.url, args.token_file)
    print(json.dumps(env.health(), ensure_ascii=False))
    observation = env.call(args.queries, anchor=args.anchor or args.queries[0])
    print(
        json.dumps(
            {
                "fresh": observation.fresh,
                "repeats": observation.repeats,
                "ids": observation.ids,
                "seconds": observation.seconds,
                "chars": len(observation.text),
            },
            ensure_ascii=False,
        )
    )
    print(observation.text[:600])


if __name__ == "__main__":
    main()
