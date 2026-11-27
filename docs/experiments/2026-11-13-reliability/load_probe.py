"""End-to-end load probe for the running API: latency, throughput, errors.

The API process orchestrates on the Mac; every model call goes to the Colab gateway. Each
request is recorded, so p50/p95 are recomputable and a failure has a question attached.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx


async def one(
    client: httpx.AsyncClient, url: str, query: str, timeout: float, escalation: str
) -> dict:
    started = time.perf_counter()
    status = 0
    error = ""
    refused = None
    citations = 0
    try:
        response = await client.post(
            url, json={"query": query, "escalation": escalation}, timeout=timeout
        )
        status = response.status_code
        if status == 200:
            body = response.json()
            answer = body.get("answer") or {}
            refused = answer.get("refused")
            citations = len(answer.get("citations") or [])
        else:
            error = response.text[:300]
    except Exception as exc:  # noqa: BLE001 - a transport failure is a load result
        error = f"{type(exc).__name__}: {exc}"[:300]
    return {
        "query": query,
        "status": status,
        "error": error,
        "refused": refused,
        "citations": citations,
        "latency_s": time.perf_counter() - started,
    }


def percentile(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    pos = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[pos]


async def level(
    client: httpx.AsyncClient,
    url: str,
    queries: list[str],
    concurrency: int,
    requests: int,
    timeout: float,
    escalation: str,
) -> dict:
    started = time.perf_counter()
    semaphore = asyncio.Semaphore(concurrency)

    async def guarded(index: int) -> dict:
        async with semaphore:
            return await one(client, url, queries[index % len(queries)], timeout, escalation)

    rows = await asyncio.gather(*(guarded(i) for i in range(requests)))
    wall = time.perf_counter() - started
    latencies = [row["latency_s"] for row in rows if row["status"] == 200]
    errors = [row for row in rows if row["status"] != 200]
    return {
        "concurrency": concurrency,
        "requests": requests,
        "wall_s": wall,
        "rps": requests / wall,
        "ok": len(latencies),
        "errors": len(errors),
        "p50_s": percentile(latencies, 0.50),
        "p95_s": percentile(latencies, 0.95),
        "p99_s": percentile(latencies, 0.99),
        "rows": rows,
    }


async def run(args: argparse.Namespace) -> None:
    rows = [
        json.loads(line)
        for line in Path(args.dataset).read_text(encoding="utf-8").splitlines()
        if line
    ][: args.questions]
    queries = [row["query"] for row in rows]
    async with httpx.AsyncClient() as client:
        await one(client, args.url, queries[0], args.timeout, args.escalation)
        results = []
        for concurrency in args.levels:
            result = await level(
                client, args.url, queries, concurrency, args.requests, args.timeout, args.escalation
            )
            results.append(result)
            print(
                json.dumps(
                    {key: value for key, value in result.items() if key != "rows"},
                    ensure_ascii=False,
                ),
                flush=True,
            )
    Path(args.out).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    with Path(args.rows_out).open("w", encoding="utf-8") as sink:
        for result in results:
            for row in result["rows"]:
                sink.write(
                    json.dumps({**row, "concurrency": result["concurrency"]}, ensure_ascii=False)
                    + "\n"
                )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8060/ask")
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--rows-out", required=True)
    parser.add_argument("--levels", nargs="+", type=int, default=[1, 4, 8, 16])
    parser.add_argument("--requests", type=int, default=40)
    parser.add_argument("--questions", type=int, default=24)
    parser.add_argument("--timeout", type=float, default=240)
    parser.add_argument("--escalation", choices=["off", "auto"], default="off")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
