"""Strict LLM-as-judge for answer correctness and groundedness.

The judge is the same checkpoint as the answerer, so its verdict is secondary evidence, not
a gate: it is reported next to deterministic numeric/F1 metrics, never instead of them.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from pathlib import Path

import httpx
import psycopg

DEFAULT_NS = "ocrrag-plain-corpus-v2_uocr2-q4km-ru-v2-20261106_giga_1024_2b02488c"
SYSTEM = """Ты — строгий аудитор ответов RAG-системы. Оценивай только по данным ниже.
Верни ОДИН JSON без пояснений вне JSON:
{"verdict":"correct|partial|incorrect|refusal_ok|refusal_bad","grounded":true|false,"label_issue":true|false,"reason":"кратко"}
Правила:
- correct: ответ содержит все ключевые факты и числа эталона, без противоречий.
- partial: часть ключевых фактов есть, часть отсутствует или искажена.
- incorrect: ответ противоречит эталону или не содержит нужных фактов.
- refusal_ok: вопрос помечен как неотвечаемый, и система отказалась.
- refusal_bad: вопрос помечен как неотвечаемый, но система дала ответ.
- grounded=true только если каждое число и каждый факт ответа буквально подтверждается цитатами.
- Если цитат нет, grounded=false. Не додумывай факты, которых нет в цитатах.
- Сверяй эталон с золотыми фрагментами. Если эталон им противоречит, суди по фрагментам и поставь label_issue=true."""


def build_prompt(row: dict, answer: dict, chunks: dict[str, str]) -> str:
    ref = row.get("reference_answer") or "(эталона нет: вопрос должен получить отказ)"
    citations = answer.get("citations") or []
    context = "\n\n".join(f"[{cid}]\n{chunks.get(cid, '')}" for cid in citations)
    gold = "\n\n".join(
        f"[{item.get('document_id')} page {item.get('page')}]\n{item.get('quote', '')}"
        for item in (row.get("evidence") or [])
    )
    return (
        f"ВОПРОС:\n{row['query']}\n\n"
        f"ДОЛЖЕН_БЫТЬ_ОТКАЗ: {bool(row.get('must_refuse'))}\n\n"
        f"ЭТАЛОННЫЙ_ОТВЕТ:\n{ref}\n\n"
        f"ЗОЛОТЫЕ_ФРАГМЕНТЫ:\n{gold[:8000] or '(нет)'}\n\n"
        f"ОТВЕТ_СИСТЕМЫ:\n{answer.get('text') or ''}\n\n"
        f"ОТКАЗ_ФЛАГ: {answer.get('refused')}\n\n"
        f"ЦИТАТЫ:\n{context[:14000] or '(нет)'}"
    )


async def judge_one(client: httpx.AsyncClient, url: str, model: str, prompt: str) -> dict:
    body = {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
        "temperature": 0,
        "max_tokens": 220,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    for attempt in range(4):
        try:
            response = await client.post(url, json=body, timeout=180)
            response.raise_for_status()
            text = response.json()["choices"][0]["message"]["content"]
            match = re.search(r"\{.*\}", text, re.S)
            if not match:
                raise ValueError(f"no json: {text[:120]}")
            parsed = json.loads(match.group(0))
            if parsed.get("verdict") not in {
                "correct",
                "partial",
                "incorrect",
                "refusal_ok",
                "refusal_bad",
            }:
                raise ValueError(f"bad verdict: {parsed}")
            return parsed
        except Exception as exc:  # noqa: BLE001 - a judge failure must be recorded, not hidden
            if attempt == 3:
                return {
                    "verdict": "error",
                    "grounded": False,
                    "label_issue": False,
                    "reason": str(exc)[:200],
                }
            await asyncio.sleep(2 * (attempt + 1))
    return {"verdict": "error", "grounded": False, "label_issue": False, "reason": "unreachable"}


async def run(args: argparse.Namespace) -> None:
    rows = {
        row["id"]: row
        for row in (
            json.loads(line)
            for line in Path(args.dataset).read_text(encoding="utf-8").splitlines()
            if line
        )
    }
    preds = [
        json.loads(line)
        for line in Path(args.predictions).read_text(encoding="utf-8").splitlines()
        if line
    ]
    with psycopg.connect("postgresql://yegor@127.0.0.1:5432/ocrrag") as conn:
        chunks = dict(
            conn.execute(
                "select chunk_id, text from rv2_chunks where ns=%s", (args.namespace,)
            ).fetchall()
        )
    semaphore = asyncio.Semaphore(args.concurrency)
    done = 0

    async with httpx.AsyncClient() as client:

        async def one(pred: dict) -> dict:
            nonlocal done
            async with semaphore:
                row = rows[pred["id"]]
                verdict = await judge_one(
                    client,
                    args.url,
                    args.model,
                    build_prompt(row, pred.get("answer") or {}, chunks),
                )
            done += 1
            if done % 25 == 0:
                print(json.dumps({"judged": done, "of": len(preds)}), flush=True)
            return {"id": pred["id"], **verdict}

        results = await asyncio.gather(*(one(pred) for pred in preds))

    path = Path(args.out)
    path.write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in results) + "\n", encoding="utf-8"
    )
    counts: dict[str, int] = {}
    for item in results:
        counts[item["verdict"]] = counts.get(item["verdict"], 0) + 1
    print(
        json.dumps(
            {
                "out": str(path),
                "counts": counts,
                "grounded": sum(1 for x in results if x["grounded"]),
            }
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--predictions", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--url", default="http://127.0.0.1:8085/v1/chat/completions")
    parser.add_argument("--model", default="Qwen3-1.7B-DPO")
    parser.add_argument("--namespace", default=DEFAULT_NS)
    parser.add_argument("--concurrency", type=int, default=4)
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
