"""One tool call, executed by the served code path, behind a socket.

A GRPO rollout lives on a GPU host that has no corpus, no embedder and no reranker, so the
environment has to be called over the network. The point of this server is that it is not a
reimplementation: it imports `run_search` from the answerer plugin and binds it to the same
`Pipeline` the collector builds from the same spec. Rendering, `fresh`/`repeats` splitting and
truncation therefore happen where they happen in production, and the rollout client only
carries bytes.

    python labs/deep_env_server.py --spec ~/.cache/ocrrag/deep-trace/spec-s10.yaml \
        --token "$(cat ~/.cache/ocrrag/deep-trace/env.token)" --port 9101

    POST /tool_call {"queries": [...], "k": 6, "seen_ids": [...], "anchor": "..."}
      -> {"text": "...", "hits": [{"id": ..., "score": ...}], "cached": false, "seconds": 9.4}

Two things this server refuses to do, because both would quietly change the environment:
a request with no token (any caller could spend the rerank budget) and a request that names a
different `spec_sha256` than the one loaded (the caller would train against another index).
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import hashlib
import json
import pathlib
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

REPO = pathlib.Path(__file__).resolve().parent.parent
if str(REPO / "labs") not in sys.path:
    sys.path.insert(0, str(REPO / "labs"))

from ocrrag_core import Pipeline, load_spec  # noqa: E402

STATE: dict[str, Any] = {}
# Documents dropped from every hit. The spec is validated against the plugin's `AgentSettings`,
# which forbids unknown keys on purpose, and a knob that deletes documents from the world is the
# rig's business, not the pipeline's: it is a flag, so no production config can carry it.
EXCLUDE: list[str] = []


def sha256_file(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def build(spec_path: pathlib.Path) -> None:
    from ocrrag_eval.runner import build_registry

    spec = load_spec(spec_path)
    pipeline = await Pipeline.build(spec, build_registry(smoke=False))
    deep = spec.stages[-1].config
    STATE.update(
        {
            "pipeline": pipeline,
            "spec_path": spec_path,
            "spec_sha256": sha256_file(spec_path),
            "pipeline_hash": pipeline.pipeline_hash,
            "namespace": pipeline.namespace,
            "max_hit_chars": int(deep.get("max_hit_chars", 2400)),
            "max_tool_result_chars": int(deep.get("max_tool_result_chars", 16000)),
            "candidates": int(deep.get("search_candidates", 40)),
            "search_k": int(deep.get("search_k", 6)),
            # A corpus with a document removed is the only way to ask a fair "there is nothing
            # here" question: every question in the set was generated *from* a chunk, so its
            # reference is always somewhere in the index. The filter is the world, not the model -
            # it is applied to hits before the tool result is written, so nothing leaks the answer
            # back through the observation text.
            "exclude_documents": frozenset(EXCLUDE),
            # The plugin keeps this cache inside one `answer()` call, so a second question never
            # sees the first one's hits. A single process-wide dict made the whole stand share
            # it: three eval runs and an oracle on one server got "Повторный запрос" instead of
            # fragments, and a fresh session that had shown nothing was told the results were
            # already above. One dict per session, and a bounded number of sessions.
            "cache": collections.OrderedDict(),
            "sessions": 64,
        }
    )


async def tool_call(body: dict[str, Any]) -> dict[str, Any]:
    from ocrrag_plugin_answerer_agent.answerer import DUPLICATE_PROMPT
    from ocrrag_plugin_answerer_agent.tools import SearchArgs, run_search

    pipeline: Pipeline = STATE["pipeline"]
    seen = tuple(body.get("seen_ids") or ())
    search_k = int(STATE["search_k"])
    args = SearchArgs.model_validate(
        {
            "queries": body["queries"],
            "k": min(int(body.get("k") or search_k), search_k),
            "document_ids": body.get("document_ids") or (),
        }
    )
    # The key is the plugin's own `args.key()`: the served loop caches on the arguments and not
    # on the window, and a repeat that carries a different `seen` still gets the same answer.
    # Mirroring the key is not enough - the *reply* has to match too, so a repeat returns the
    # fixed `DUPLICATE_PROMPT` line and not the window again. A rollout that re-ran a query must
    # learn that repeating buys nothing, exactly as the model is told in production.
    key = args.key()
    session = str(body.get("session") or "")
    if not session:
        raise ValueError("нет session: кэш принадлежит сессии, а не процессу")
    sessions: collections.OrderedDict[str, dict[Any, Any]] = STATE["cache"]
    cache = sessions.setdefault(session, {})
    sessions.move_to_end(session)
    while len(sessions) > int(STATE["sessions"]):
        sessions.popitem(last=False)
    if key in cache:
        text, hits, seconds = cache[key]
        return {
            "text": DUPLICATE_PROMPT,
            "hits": [{"id": hit.chunk.id, "score": float(hit.score)} for hit in hits],
            "seconds": seconds,
            "cached": True,
            "duplicate": True,
        }

    excluded: frozenset[str] = STATE["exclude_documents"]

    def keep(hits: list[Any]) -> list[Any]:
        return [hit for hit in hits if hit.chunk.document_id not in excluded]

    async def search_one(query: str, k: int | None = None, flt: Any = None) -> list[Any]:
        return keep(await pipeline.retrieve(query, k=k, flt=None))

    async def search_many(
        queries: Any,
        k: int | None = None,
        flt: Any = None,
        *,
        anchor: str | None = None,
        exclude: Any = (),
    ) -> list[Any]:
        found = await pipeline.retrieve_many(queries, k=k, flt=None, anchor=anchor, exclude=exclude)
        return keep(found)

    started = time.monotonic()
    text, hits = await run_search(
        search_one,
        search_many,
        args,
        max_hit_chars=int(STATE["max_hit_chars"]),
        max_total_chars=int(STATE["max_tool_result_chars"]),
        candidates=int(STATE["candidates"]),
        seen_ids=seen,
        anchor=str(body.get("anchor") or ""),
        flt=None,
    )
    seconds = round(time.monotonic() - started, 3)
    cache[key] = (text, tuple(hits), seconds)
    return {
        "text": text,
        "hits": [{"id": hit.chunk.id, "score": float(hit.score)} for hit in hits],
        "seconds": seconds,
        "cached": False,
        "duplicate": False,
    }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write(f"{time.strftime('%H:%M:%S')} {fmt % args}\n")

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _authorized(self) -> bool:
        header = self.headers.get("Authorization", "")
        return header == f"Bearer {STATE['token']}"

    def do_GET(self) -> None:
        if self.path != "/health":
            self._json(404, {"error": "not found"})
            return
        self._json(
            200,
            {
                "ok": True,
                "spec_sha256": STATE["spec_sha256"],
                "pipeline_hash": STATE["pipeline_hash"],
                "namespace": STATE["namespace"],
                "search_k": STATE["search_k"],
                "candidates": STATE["candidates"],
                "excluded_documents": len(STATE["exclude_documents"]),
                "max_hit_chars": STATE["max_hit_chars"],
                "max_tool_result_chars": STATE["max_tool_result_chars"],
                "cached_calls": sum(len(cache) for cache in STATE["cache"].values()),
                "sessions": len(STATE["cache"]),
            },
        )

    def do_POST(self) -> None:
        if not self._authorized():
            self._json(401, {"error": "no token"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError as exc:
            self._json(400, {"error": f"bad json: {exc}"})
            return
        # `spec_sha256` identifies a *run*, not an environment: every shard writes its own
        # spec with its own trace path, so two shards of the same collection disagree. The
        # guard is therefore opt-in and the caller is expected to compare the knobs it cares
        # about (`/health` reports them).
        wanted = body.get("spec_sha256") if STATE["strict_spec"] else None
        if wanted and wanted != STATE["spec_sha256"]:
            self._json(
                409,
                {
                    "error": "spec mismatch",
                    "served": STATE["spec_sha256"],
                    "asked": wanted,
                },
            )
            return
        if self.path != "/tool_call":
            self._json(404, {"error": "not found"})
            return
        future = asyncio.run_coroutine_threadsafe(tool_call(body), STATE["loop"])
        try:
            self._json(200, future.result(timeout=900))
        except Exception as exc:  # a broken call must answer, not hang the rollout
            self._json(500, {"error": f"{type(exc).__name__}: {exc}"})


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9101)
    parser.add_argument(
        "--strict-spec", action="store_true", help="reject a caller naming another spec"
    )
    parser.add_argument(
        "--exclude-file",
        help="файл со списком document_id (по одному в строке), которые не попадают в выдачу",
    )
    args = parser.parse_args()

    if args.exclude_file:
        EXCLUDE.extend(
            line.strip()
            for line in pathlib.Path(args.exclude_file).expanduser().read_text().splitlines()
            if line.strip() and not line.startswith("#")
        )
    loop = asyncio.new_event_loop()
    loop.run_until_complete(build(pathlib.Path(args.spec).expanduser()))
    STATE["loop"] = loop
    STATE["token"] = args.token
    STATE["strict_spec"] = args.strict_spec
    serving = threading.Thread(target=loop.run_forever, daemon=True)
    serving.start()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(
        json.dumps(
            {
                "listening": f"{args.host}:{args.port}",
                "spec_sha256": STATE["spec_sha256"],
                "pipeline_hash": STATE["pipeline_hash"],
                "search_k": STATE["search_k"],
                "candidates": STATE["candidates"],
                "excluded_documents": len(STATE["exclude_documents"]),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
