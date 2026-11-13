"""Answer a dataset through the running API with bounded concurrency.

Retrieval is recorded separately by `ocrrag_eval run`; this script takes those chunk ids,
asks the real `/ask` endpoint, and merges the answer back. It never writes to the store,
so several runs can share one ingested namespace without pgvector lock contention.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx


def load_jsonl(path: str | Path) -> list[dict]:
    return [
        json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line
    ]


async def ask(
    client: httpx.AsyncClient, url: str, query: str, escalation: str, attempt: int = 0
) -> dict:
    try:
        response = await client.post(
            url,
            json={"query": query, "escalation": escalation},
            timeout=240,
        )
        response.raise_for_status()
        return response.json()["answer"]
    except Exception as exc:  # noqa: BLE001 - retry, then record the failure
        if attempt >= 3:
            return {
                "text": "",
                "citations": [],
                "refused": None,
                "error": f"{type(exc).__name__}: {exc}"[:300],
            }
        await asyncio.sleep(2 * (attempt + 1))
        return await ask(client, url, query, escalation, attempt + 1)


async def run(args: argparse.Namespace) -> None:
    dataset = load_jsonl(args.dataset)
    base = {row["id"]: row for row in load_jsonl(args.base)}
    out = Path(args.out)
    done: dict[str, dict] = {}
    if args.resume and out.exists():
        done = {row["id"]: row for row in load_jsonl(out)}
    pending = [row for row in dataset if row["id"] not in done]
    semaphore = asyncio.Semaphore(args.concurrency)
    errors: list[dict] = []
    started = time.perf_counter()
    write_lock = asyncio.Lock()

    def write_progress() -> None:
        rows = [done[row["id"]] for row in dataset if row["id"] in done]
        out.write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
            encoding="utf-8",
        )

    async with httpx.AsyncClient() as client:

        async def one(row: dict) -> None:
            async with semaphore:
                answer = await ask(client, args.url, row["query"], args.escalation)
            citations = [
                item.get("chunk_id")
                for item in answer.get("citations") or []
                if item.get("chunk_id")
            ]
            pred = base[row["id"]]
            if answer.get("error"):
                errors.append({"id": row["id"], "error": answer["error"]})
            done[row["id"]] = {
                "id": row["id"],
                "chunk_ids": pred["chunk_ids"],
                "document_ids": pred.get("document_ids", []),
                "answer": {
                    "text": answer.get("text") or "",
                    "citations": citations,
                    "refused": answer.get("refused"),
                },
            }
            if len(done) % 10 == 0:
                async with write_lock:
                    write_progress()
                elapsed = time.perf_counter() - started
                print(
                    json.dumps(
                        {
                            "answered": len(done),
                            "of": len(dataset),
                            "rate_per_min": 60 * len(done) / elapsed,
                        }
                    ),
                    flush=True,
                )

        await asyncio.gather(*(one(row) for row in pending))

    rows = [done[row["id"]] for row in dataset if row["id"] in done]
    write_progress()
    Path(args.errors_out).write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in errors) + ("\n" if errors else ""),
        encoding="utf-8",
    )
    print(json.dumps({"out": str(out), "rows": len(rows), "errors": len(errors)}))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--base", required=True, help="retrieval predictions from ocrrag_eval run")
    parser.add_argument("--out", required=True)
    parser.add_argument("--errors-out", required=True)
    parser.add_argument("--url", default="http://127.0.0.1:8060/ask")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--escalation", choices=["off", "auto"], default="auto")
    parser.add_argument("--resume", action="store_true")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
