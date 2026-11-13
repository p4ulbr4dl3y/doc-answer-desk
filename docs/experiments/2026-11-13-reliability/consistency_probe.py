"""Repeat the same numeric questions and measure answer stability."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from collections import Counter
from pathlib import Path

import httpx

NUM = re.compile(r"\d[\d\s.,]*\d?")


def numbers(text: str) -> Counter[str]:
    out: Counter[str] = Counter()
    for raw in NUM.findall((text or "").replace("\u00a0", " ").replace("\u202f", " ")):
        raw = raw.replace(" ", "").replace(",", ".").rstrip(".")
        try:
            out[f"{float(raw):.10g}"] += 1
        except ValueError:
            continue
    return out


async def ask(
    client: httpx.AsyncClient, url: str, query: str, escalation: str, attempts: int = 2
) -> dict:
    try:
        response = await client.post(
            url, json={"query": query, "escalation": escalation}, timeout=240
        )
        response.raise_for_status()
        return response.json()["answer"]
    except Exception as exc:  # noqa: BLE001
        if attempts <= 0:
            return {"text": "", "refused": None, "error": f"{type(exc).__name__}: {exc}"[:200]}
        await asyncio.sleep(2)
        return await ask(client, url, query, escalation, attempts - 1)


async def run(args: argparse.Namespace) -> None:
    prediction = {
        row["id"]: row
        for row in map(json.loads, Path(args.predictions).read_text(encoding="utf-8").splitlines())
    }
    dataset = {
        row["id"]: row
        for row in map(json.loads, Path(args.dataset).read_text(encoding="utf-8").splitlines())
    }
    ids = [
        qid
        for qid, row in dataset.items()
        if not row.get("must_refuse")
        and row.get("type") in ("table", "fact")
        and prediction.get(qid, {}).get("answer", {}).get("text")
    ]
    ids = ids[:: max(1, len(ids) // args.sample)][: args.sample]
    semaphore = asyncio.Semaphore(args.concurrency)
    results: list[dict] = []
    async with httpx.AsyncClient() as client:

        async def one(qid: str) -> None:
            query = dataset[qid]["query"]
            answers = []
            for _ in range(args.repeats):
                async with semaphore:
                    answers.append(await ask(client, args.url, query, args.escalation))
            texts = [answer.get("text") or "" for answer in answers]
            number_sets = [set(numbers(text).elements()) for text in texts]
            first = number_sets[0]
            results.append(
                {
                    "id": qid,
                    "query": query,
                    "texts": texts,
                    "refused": [answer.get("refused") for answer in answers],
                    "numeric_sets": [sorted(values) for values in number_sets],
                    "stable_numeric": all(values == first for values in number_sets),
                    "stable_text": all(text == texts[0] for text in texts),
                }
            )
            print(
                json.dumps({"id": qid, "stable_numeric": results[-1]["stable_numeric"]}), flush=True
            )

        await asyncio.gather(*(one(qid) for qid in ids))
    report = {
        "questions": len(results),
        "repeats": args.repeats,
        "stable_numeric_rate": sum(item["stable_numeric"] for item in results) / len(results)
        if results
        else 0.0,
        "stable_text_rate": sum(item["stable_text"] for item in results) / len(results)
        if results
        else 0.0,
        "results": sorted(results, key=lambda item: item["id"]),
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps({k: report[k] for k in ("questions", "stable_numeric_rate", "stable_text_rate")})
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--predictions", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--url", default="http://127.0.0.1:8060/ask")
    parser.add_argument("--sample", type=int, default=60)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--escalation", choices=["off", "auto"], default="off")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
