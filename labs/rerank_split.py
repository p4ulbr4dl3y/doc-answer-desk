"""Split the rerank load between several hosts and keep the answer reproducible.

The reranker is the only part of a search that costs real time: 40 candidates,
8 documents per request, 2.9 docs/s on the firebat CPU against 8.8 docs/s on one
Mac (Metal) instance and 17.8 docs/s on two Mac instances. Two hosts therefore
serve several times the searches of one.

Both hosts score with the same weights, but they do not score identically: the
Metal and the CPU kernels differ by ~0.01 in the logit, and near-ties swap by
one chunk. A question must therefore always be reranked by the same host, or it
would get two different windows across runs. The routing key is the query text,
so the window of a question does not depend on which shard collected it.

    .venv/bin/python labs/rerank_split.py --listen 8097 \\
        --upstream mac-a=http://127.0.0.1:8092=3 \\
        --upstream mac-b=http://127.0.0.1:8096=3 \\
        --upstream cpu-a=http://127.0.0.1:8090=2 \\
        --upstream cpu-b=http://127.0.0.1:8094=2

Stdlib only: the collection box has no fastapi, and the proxy must not be a
reason to install one.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

UPSTREAMS: list[tuple[str, str, int]] = []
STATS: dict[str, dict[str, Any]] = {}
LOCK = threading.Lock()
LOG_PATH: str | None = None
LOG_LOCK = threading.Lock()


def log_request(record: dict[str, Any]) -> None:
    """Keep the whole rerank call, not only its outcome.

    The dataset is built from the windows the teacher saw. If the reranker later
    has to be audited - which host scored a window, what the candidate set was,
    what the scores were - the trace of the model is not enough: the model only
    sees the top of the ranking. The document ids are not in the request either,
    so the log carries a hash of every document text, which maps back to the
    chunk ids through the corpus.
    """
    if not LOG_PATH:
        return
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with LOG_LOCK, open(LOG_PATH, "a", encoding="utf-8") as sink:
        sink.write(line)


def pick(query: str) -> tuple[str, str]:
    """Hash the query into a fixed share of the traffic.

    The hash is over the query alone: the same question always gets the same
    host, whatever else runs on the box.
    """
    digest = hashlib.sha256(query.encode("utf-8")).digest()
    slot = int.from_bytes(digest[:4], "big") % 1000
    total = sum(share for _, _, share in UPSTREAMS)
    point = slot * total / 1000
    passed = 0.0
    for name, base, share in UPSTREAMS:
        passed += share
        if point < passed:
            return name, base
    return UPSTREAMS[-1][0], UPSTREAMS[-1][1]


def bump(name: str, ok: bool, seconds: float) -> None:
    with LOCK:
        counter = STATS.setdefault(name, {"ok": 0, "fail": 0, "seconds": 0.0})
        counter["ok" if ok else "fail"] += 1
        counter["seconds"] = round(counter["seconds"] + seconds, 1)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: Any) -> None:
        return

    def _reply(self, status: int, payload: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        if self.path.startswith("/stats"):
            with LOCK:
                self._reply(200, json.dumps(STATS, ensure_ascii=False).encode("utf-8"))
            return
        self._reply(200, json.dumps({"ok": True}).encode("utf-8"))

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        try:
            payload = json.loads(body)
            query = str(payload.get("query") or "")
            documents = [str(text) for text in (payload.get("documents") or [])]
        except (json.JSONDecodeError, TypeError):
            query = ""
            documents = []
        name, base = pick(query)
        request = urllib.request.Request(
            f"{base}/rerank",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        started = time.monotonic()
        try:
            # The caller gives up at 120s (`rerank_llamacpp.settings.timeout_s`), so holding the
            # socket for ten minutes buys nothing and freezes the collector instead of failing
            # the trace: on 5 Nov a dead fleet left 21 shards blocked with two seconds of CPU
            # between them for three and a half hours. A dead upstream must answer within the
            # caller's patience.
            with urllib.request.urlopen(request, timeout=120) as response:
                payload = response.read()
                status = response.status
        except urllib.error.HTTPError as exc:
            payload = exc.read()
            status = exc.code
        except (urllib.error.URLError, TimeoutError) as exc:
            bump(name, False, time.monotonic() - started)
            log_request(
                {
                    "ts": round(started, 3),
                    "upstream": name,
                    "query": query,
                    "documents": len(documents),
                    "ok": False,
                    "error": str(exc)[:200],
                }
            )
            self._reply(
                502, json.dumps({"error": {"message": f"upstream {name}: {exc}"}}).encode("utf-8")
            )
            return
        seconds = round(time.monotonic() - started, 3)
        bump(name, status < 400, seconds)
        scores: list[float] = []
        try:
            scores = [
                float(item.get("relevance_score", 0.0))
                for item in (json.loads(payload).get("results") or [])
            ]
        except (json.JSONDecodeError, TypeError, ValueError):
            scores = []
        log_request(
            {
                "ts": round(started, 3),
                "upstream": name,
                "query": query,
                "documents": len(documents),
                "document_hashes": [
                    hashlib.sha1(text.encode("utf-8")).hexdigest()[:16] for text in documents
                ],
                "scores": scores,
                "seconds": seconds,
                "ok": status < 400,
            }
        )
        self._reply(status, payload)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rerank_split", description=__doc__.splitlines()[0])
    parser.add_argument("--listen", type=int, default=8097)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument(
        "--upstream",
        action="append",
        default=[],
        help="name=url=weight, the weight is the share of the traffic in tenths",
    )
    parser.add_argument("--log", default="", help="JSONL with every rerank call")
    args = parser.parse_args(argv)

    global LOG_PATH
    LOG_PATH = args.log or None
    if LOG_PATH:
        Path(LOG_PATH).parent.mkdir(parents=True, exist_ok=True)

    for item in args.upstream:
        name, url, weight = item.split("=")
        UPSTREAMS.append((name, url, int(weight)))
    if not UPSTREAMS:
        raise SystemExit("rerank_split: no upstream")

    server = ThreadingHTTPServer((args.host, args.listen), Handler)
    server.daemon_threads = True
    print(json.dumps({"listen": args.listen, "upstreams": UPSTREAMS}), flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
