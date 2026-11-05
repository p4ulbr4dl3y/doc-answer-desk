"""Replay recorded tool calls against the live stack and diff the bytes.

The whole point of putting the environment behind a socket is that a rollout on a GPU host
sees exactly what the served model sees. That claim is testable without a GPU: take a trace
that already holds a tool call, send the same arguments to the live server, and compare the
observation text character by character.

A mismatch is not a small thing - it means every reward computed on the rollouts is computed
against an environment the model is not served by - so the report is a diff, not a score.

    python labs/deep_replay.py --traces '~/.cache/ocrrag/deep-trace/deep-only-s*.jsonl' \
        --url http://127.0.0.1:9101 --token-file ~/.cache/ocrrag/deep-trace/env.token --limit 5
"""

from __future__ import annotations

import argparse
import glob
import json
import pathlib
import re
import urllib.error
import urllib.request

CHUNK = re.compile(r"\[([0-9a-f]{16})\]")


def call(url: str, token: str, body: dict) -> dict:
    request = urllib.request.Request(
        f"{url.rstrip('/')}/tool_call",
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(request, timeout=900) as response:
        return json.loads(response.read())


def first_diff(left: str, right: str) -> str:
    for index, (a, b) in enumerate(zip(left, right, strict=False)):
        if a != b:
            window = right[max(0, index - 40) : index + 40]
            return f"at {index}: served={a!r} recorded={b!r} | ...{window!r}"
    return f"prefix equal, lengths {len(left)} vs {len(right)}"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--traces", nargs="+", required=True)
    parser.add_argument("--url", default="http://127.0.0.1:9101")
    parser.add_argument("--token-file", required=True)
    parser.add_argument("--limit", type=int, default=5, help="traces to replay")
    parser.add_argument("--searches", type=int, default=1, help="tool calls per trace")
    args = parser.parse_args()

    token = pathlib.Path(args.token_file).expanduser().read_text().strip()
    paths = [
        pathlib.Path(p).expanduser()
        for pattern in args.traces
        for p in glob.glob(str(expanded(pattern)))
    ]
    traces = []
    for path in paths:
        traces.extend(json.loads(line) for line in path.read_text().splitlines() if line.strip())

    reports = []
    for trace in traces[: args.limit]:
        recorded = {
            message.get("tool_call_id"): message.get("content") or ""
            for message in trace["messages"]
            if message.get("role") == "tool"
        }
        # `checked` in the deep pass is the ids of the window the primary was shown, and they
        # are the ones rendered into the first user message. Parsing them back is how the
        # replay gets the same `exclude` the live call had.
        user = next(m for m in trace["messages"] if m.get("role") == "user")
        seen = CHUNK.findall(user.get("content") or "")
        for search in trace["searches"][: args.searches]:
            served = call(
                args.url,
                token,
                {
                    "queries": search["queries"],
                    "k": int(trace["limits"].get("search_k") or 6),
                    "seen_ids": seen,
                    "anchor": trace["query"],
                    "spec_sha256": trace["meta"].get("spec_sha256"),
                },
            )
            want = recorded.get(search["call_id"], "")
            ids_want = [hit["id"] for hit in search["hits"]]
            ids_got = [hit["id"] for hit in served["hits"]]
            scores = [
                abs(a.get("score", 0.0) - b.get("score", 0.0))
                for a, b in zip(search["hits"], served["hits"], strict=False)
            ]
            reports.append(
                {
                    "id": trace["meta"].get("id") or trace["query"][:40],
                    "call": search["call_id"][:14],
                    "text_equal": served["text"] == want,
                    "text_diff": "" if served["text"] == want else first_diff(served["text"], want),
                    "hits_equal": ids_got == ids_want,
                    "ids_diff": "" if ids_got == ids_want else f"{ids_got} vs {ids_want}",
                    "score_max_delta": round(max(scores), 6) if scores else None,
                    "seconds": served["seconds"],
                    "cached": served["cached"],
                }
            )

    equal = sum(1 for r in reports if r["text_equal"])
    print(
        json.dumps(
            {
                "calls": len(reports),
                "text_equal": equal,
                "hits_equal": sum(1 for r in reports if r["hits_equal"]),
                "report": reports,
            },
            ensure_ascii=False,
        )
    )


def expanded(pattern: str) -> str:
    return str(pathlib.Path(pattern).expanduser())


if __name__ == "__main__":
    main()
