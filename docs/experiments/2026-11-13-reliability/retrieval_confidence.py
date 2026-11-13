"""Top rerank score per question: can a confidence floor separate OOD from answerable?

Report-zone script: it shells out to `ocrrag search` so it uses the same pipeline as the
benchmark, then writes one JSON record per question. It makes no decision itself; the
threshold is chosen only after looking at both distributions.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def _search(query: str, spec: str, limit: int) -> dict:
    env = {key: value for key, value in os.environ.items() if "PROXY" not in key.upper()}
    command = [
        "uv",
        "run",
        "ocrrag",
        "search",
        query,
        "--spec",
        spec,
        "--limit",
        str(limit),
        "--json",
        "-q",
    ]
    done = subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
    )
    return json.loads(done.stdout)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", required=True, action="append")
    parser.add_argument("--spec", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()

    records: list[dict] = []
    for path in args.dataset:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            payload = _search(row["query"], args.spec, args.limit)
            scores = [
                float(hit["score"])
                for hit in payload.get("hits", [])
                if hit.get("score") is not None
            ]
            top = scores[0] if scores else None
            second = scores[1] if len(scores) > 1 else None
            records.append(
                {
                    "id": row["id"],
                    "type": row.get("type", ""),
                    "must_refuse": bool(row.get("must_refuse")),
                    "query": row["query"],
                    "scores": scores,
                    "top": top,
                    "second": second,
                    "margin": None if top is None or second is None else top - second,
                }
            )
            print(f"{row['id']} top={top}", file=sys.stderr)

    Path(args.out).write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in records) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
