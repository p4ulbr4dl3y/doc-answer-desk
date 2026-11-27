"""How the deep collection is doing: traces, rejections, rerank throughput.

.venv/bin/python labs/collect_stats.py [--window 120]
"""

from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import pathlib
import statistics
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", default=str(Path.home() / ".cache/ocrrag/deep-trace"))
    parser.add_argument("--window", type=float, default=180.0)
    parser.add_argument("--expect", type=int, default=829, help="rows in the run")
    args = parser.parse_args()

    state = Path(args.state)

    def read(path: str) -> list[str]:
        return pathlib.Path(path).read_text(encoding="utf-8").splitlines()

    traces = [
        json.loads(line)
        for path in sorted(glob.glob(str(state / "deep-only-s*.jsonl")))
        for line in read(path)
        if line.strip()
    ]
    summaries = []
    for path in sorted(glob.glob(str(state / "deep-summary-s*.jsonl"))):
        for line in read(path):
            if line.strip():
                summaries.append(json.loads(line))

    ok = [row for row in summaries if not row.get("error")]
    errors = collections.Counter(
        str(row.get("error") or "").split(":")[0] for row in summaries if row.get("error")
    )
    refused = sum(1 for trace in traces if (trace.get("answer") or {}).get("refused"))
    print(f"traces {len(traces)}  refused {refused}")
    print(f"summary ok {len(ok)}  error {len(errors and summaries) - len(ok)}")
    if errors:
        for key, count in errors.most_common(4):
            print(f"  {count:4d}  {key}")
    if ok:
        print(
            f"seconds mean {statistics.mean(row.get('seconds') or 0 for row in ok):.0f} "
            f"max {max(row.get('seconds') or 0 for row in ok):.0f}"
        )

    calls = state / "rerank-calls.jsonl"
    if calls.exists():
        rows = [json.loads(line) for line in read(str(calls)) if line.strip()]
        if rows:
            now = max(row["ts"] for row in rows)
            for window in (args.window, args.window * 5):
                last = [row for row in rows if row["ts"] > now - window]
                docs = sum(row["documents"] for row in last)
                rate = docs / window
                left = max(args.expect - len(traces), 0)
                eta = left * 80 / rate / 3600 if rate else 0
                print(
                    f"{window:5.0f}s: reqs {len(last):4d} docs {docs:5d} "
                    f"docs/s {rate:.2f} ETA {eta:.1f}h"
                )

    logs = sorted(glob.glob(str(state / "shard-[0-9]*.log")))
    active = collections.Counter()
    for path in logs:
        tail = [line for line in read(path) if line.startswith("[")]
        if tail:
            active[path] = tail[-1][:60]
    print(f"shards with progress lines: {len(active)}/{len(logs)}")
    for path, line in list(active.items())[:3]:
        print(f"  {os.path.basename(path)}: {line}")
    print("now", time.strftime("%H:%M:%S"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
