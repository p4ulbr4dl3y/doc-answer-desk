"""A stand-in for the retrieval environment when the stand only answers.

`deep_rollout_eval.py` calls `/health` once, before the first row: the stand is required to say
which spec it measured against. An answering stand needs nothing else - every row already carries
the window the searcher handed over, and `tool_calls` stays 0 on all of them. Tunneling a live
environment to the box for that one call would make the whole run depend on the Mac being awake,
and reverse tunnels fail in the one way an eval must not: silently, half an hour in.

So an answering stand points `--url` here. `/tool_call` answers 501 on purpose: if a row ever
starts searching, the run has to fail loudly, because then the stub - not the searcher - is what
the numbers describe.

    python labs/colab/env_stub.py --port 9101
"""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STUB = {
    "ok": True,
    "stub": True,
    "spec_sha256": "stub",
    "namespace": "stub",
    "note": "answering stand: windows come from the rows, not from a search",
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path.startswith("/health"):
            self._send(200, STUB)
        else:
            self._send(404, {"error": "stub"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        self._send(501, {"error": "env stub: this stand must not search"})

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"stub {self.address_string()} {fmt % args}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=9101)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args(argv)
    print(json.dumps({"listening": f"{args.host}:{args.port}", **STUB}), flush=True)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
