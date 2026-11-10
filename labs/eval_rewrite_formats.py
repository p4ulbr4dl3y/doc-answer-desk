"""Benchmark different query rewrite formats on Qwen3-1.7B with hybrid retrieval.

Compares:
1. none: No rewrite (original user query directly)
2. plain_lines: Current baseline (3 lines plain text via DEFAULT_REWRITE_PROMPT)
3. aspect_triad: JSON {"focus": ..., "context": ..., "hyde": ...}
4. dual_aspect: JSON {"focus": ..., "hyde": ...}
"""

from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import sys
import time
import httpx

from ocrrag_eval.runner import load_spec_with_overrides
from ocrrag_core import Pipeline
from ocrrag_eval import build_registry
from ocrrag_plugin_answerer_rewrite.answerer import parse_rewrite_queries
from ocrrag_plugin_answerer_rewrite.settings import (
    DEFAULT_REWRITE_FEW_SHOT,
    DEFAULT_REWRITE_PROMPT,
)

TRIAD_PROMPT = """Ты готовишь поисковые запросы по корпусу официальных документов.
Из вопроса пользователя сформируй JSON с тремя разными ракурсами поиска:
- "focus": ключевые слова и дословные сущности (номера, даты, коды, суммы, аббревиатуры) без вопросительных слов.
- "context": родительский контекст, тема раздела, организация, нормативный акт или регламент.
- "hyde": утвердительное предложение-ответ (как данный факт записан в самом документе).

Формат вывода строго JSON:
{"focus": "...", "context": "...", "hyde": "..."}"""

TRIAD_FEW_SHOT = [
    (
        "Вопрос: Сколько тысяч рублей планом на 2014 год предусмотрено на эксплуатацию средств телекоммуникаций (код строки 29)?",
        json.dumps({
            "focus": "план 2014 код строки 29 телекоммуникации эксплуатация средств",
            "context": "план информатизации ФНС финансирование расходов",
            "hyde": "На эксплуатацию средств телекоммуникаций (код строки 29) планом на 2014 год предусмотрено тысяч рублей",
        }, ensure_ascii=False)
    )
]

DUAL_PROMPT = """Ты готовишь поисковые запросы по корпусу официальных документов.
Из вопроса пользователя сформируй JSON с двумя ракурсами поиска:
- "focus": ключевые слова и дословные сущности (номера, даты, коды, суммы) без вопросительных слов.
- "hyde": утвердительное предложение-ответ (как данный факт записан в документе).

Формат вывода строго JSON:
{"focus": "...", "hyde": "..."}"""

DUAL_FEW_SHOT = [
    (
        "Вопрос: Сколько тысяч рублей планом на 2014 год предусмотрено на эксплуатацию средств телекоммуникаций (код строки 29)?",
        json.dumps({
            "focus": "план 2014 код строки 29 телекоммуникации эксплуатация",
            "hyde": "На эксплуатацию средств телекоммуникаций код строки 29 планом предусмотрено",
        }, ensure_ascii=False)
    )
]

TRIAD_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "triad_queries",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "focus": {"type": "string"},
                "context": {"type": "string"},
                "hyde": {"type": "string"},
            },
            "required": ["focus", "context", "hyde"],
            "additionalProperties": False,
        },
    },
}

DUAL_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "dual_queries",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "focus": {"type": "string"},
                "hyde": {"type": "string"},
            },
            "required": ["focus", "hyde"],
            "additionalProperties": False,
        },
    },
}


async def call_qwen(
    client: httpx.AsyncClient,
    endpoint: str,
    messages: list[dict[str, str]],
    *,
    response_format: dict | None = None,
    max_tokens: int = 150,
) -> tuple[str, float, int]:
    body: dict = {
        "model": "Qwen3-1.7B",
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    if response_format:
        body["response_format"] = response_format

    for attempt in range(1, 4):
        try:
            t0 = time.monotonic()
            resp = await client.post(f"{endpoint.rstrip('/')}/v1/chat/completions", json=body, timeout=60.0)
            dur = time.monotonic() - t0
            data = resp.json()
            choice = data["choices"][0]["message"]
            tokens = data.get("usage", {}).get("completion_tokens", 0)
            return choice.get("content", ""), dur, tokens
        except (httpx.TransportError, httpx.RemoteProtocolError, httpx.ReadTimeout):
            if attempt == 3:
                raise
            await asyncio.sleep(1.0 * attempt)
    return "", 0.0, 0


async def rewrite_plain(client: httpx.AsyncClient, endpoint: str, query: str) -> tuple[list[str], float, int]:
    messages = [{"role": "system", "content": DEFAULT_REWRITE_PROMPT.replace("{num_queries}", "3")}]
    for u, a in DEFAULT_REWRITE_FEW_SHOT:
        messages.append({"role": "user", "content": u})
        messages.append({"role": "assistant", "content": a})
    messages.append({"role": "user", "content": f"Вопрос: {query}"})

    content, dur, tokens = await call_qwen(client, endpoint, messages, max_tokens=120)
    queries = parse_rewrite_queries(content, 3)
    if not queries:
        queries = [query]
    return queries, dur, tokens


async def rewrite_triad(client: httpx.AsyncClient, endpoint: str, query: str) -> tuple[list[str], float, int]:
    messages = [{"role": "system", "content": TRIAD_PROMPT}]
    for u, a in TRIAD_FEW_SHOT:
        messages.append({"role": "user", "content": u})
        messages.append({"role": "assistant", "content": a})
    messages.append({"role": "user", "content": f"Вопрос: {query}"})

    content, dur, tokens = await call_qwen(client, endpoint, messages, response_format=TRIAD_SCHEMA, max_tokens=150)
    try:
        data = json.loads(content)
        queries = [data["focus"], data["context"], data["hyde"]]
        queries = [q.strip() for q in queries if q.strip()]
        if not queries:
            queries = [query]
    except Exception:
        queries = [query]
    return queries, dur, tokens


async def rewrite_dual(client: httpx.AsyncClient, endpoint: str, query: str) -> tuple[list[str], float, int]:
    messages = [{"role": "system", "content": DUAL_PROMPT}]
    for u, a in DUAL_FEW_SHOT:
        messages.append({"role": "user", "content": u})
        messages.append({"role": "assistant", "content": a})
    messages.append({"role": "user", "content": f"Вопрос: {query}"})

    content, dur, tokens = await call_qwen(client, endpoint, messages, response_format=DUAL_SCHEMA, max_tokens=120)
    try:
        data = json.loads(content)
        queries = [data["focus"], data["hyde"]]
        queries = [q.strip() for q in queries if q.strip()]
        if not queries:
            queries = [query]
    except Exception:
        queries = [query]
    return queries, dur, tokens


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", default="configs/experiments/retrieval-v2/corpus-v2-prod-hybrid-rerank-qwen3.yaml")
    parser.add_argument("--endpoint", default="http://127.0.0.1:8085")
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--out", default="docs/experiments/2026-11-10-qwen3-rewrite-formats.jsonl")
    args = parser.parse_args()

    # Load questions and gold labels
    rows = [json.loads(l) for l in open("data/golden/plain-corpus-v2.jsonl") if l.strip()]
    labels = json.load(open("data/golden/plain-corpus-v2.labels.json"))

    hard_items = []
    for r in rows:
        if r.get("split") != "dev" or r.get("type") not in ("fact", "table"):
            continue
        qid = r["id"]
        lbl = labels.get(qid, {})
        dr = lbl.get("dense_rank") or 999
        lr = lbl.get("lexical_rank") or 999
        gold = lbl.get("gold_chunks", [])
        if not gold:
            continue
        # Hard: rank > 1 or hard flag
        if min(dr, lr) > 1 or lbl.get("hard"):
            hard_items.append((r, gold, min(dr, lr)))

    print(f"Loaded {len(hard_items)} candidate hard questions. Taking top {min(args.limit, len(hard_items))}.")
    test_set = hard_items[:args.limit]

    # Build Pipeline
    reg = build_registry(smoke=False)
    spec = load_spec_with_overrides(args.spec)
    pipe = await Pipeline.build(spec, reg)
    pipe.namespace = "ocrrag-plain-corpus-v2_uocr2-q4km-ru-v2-20261106_giga_1024_ee02cd22"

    modes = ["none", "plain_lines", "aspect_triad", "dual_aspect"]
    metrics = {m: {"h1": 0, "h3": 0, "h5": 0, "h10": 0, "mrr": 0.0, "time": 0.0, "tokens": 0} for m in modes}

    out_file = pathlib.Path(args.out)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    done_ids = set()
    if out_file.exists():
        for line in out_file.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    done_ids.add(json.loads(line).get("id"))
                except Exception:
                    pass
    print(f"Already completed: {len(done_ids)} questions. Resuming...")
    out_f = open(out_file, "a", encoding="utf-8")

    async with httpx.AsyncClient() as http_client:
        for idx, (item, gold_chunks, baseline_rank) in enumerate(test_set, start=1):
            qid = item["id"]
            if qid in done_ids:
                continue
            query = item["query"]
            gold_set = set(gold_chunks)

            print(f"\n[{idx}/{len(test_set)}] {qid}: {query[:60]}... (base rank: {baseline_rank})")
            row_res = {"id": qid, "query": query, "baseline_rank": baseline_rank, "modes": {}}

            for mode in modes:
                # 1. Rewrite step
                if mode == "none":
                    queries, dur, tokens = [query], 0.0, 0
                elif mode == "plain_lines":
                    queries, dur, tokens = await rewrite_plain(http_client, args.endpoint, query)
                elif mode == "aspect_triad":
                    queries, dur, tokens = await rewrite_triad(http_client, args.endpoint, query)
                elif mode == "dual_aspect":
                    queries, dur, tokens = await rewrite_dual(http_client, args.endpoint, query)

                # 2. Retrieval step
                t_ret = time.monotonic()
                hits = await pipe.retrieve_many(queries, k=10, anchor=query)
                ret_dur = time.monotonic() - t_ret

                hit_ids = [h.chunk.id for h in hits]
                rank = None
                for r_idx, hid in enumerate(hit_ids, start=1):
                    if hid in gold_set:
                        rank = r_idx
                        break

                # Update metrics
                m = metrics[mode]
                m["time"] += dur
                m["tokens"] += tokens
                if rank is not None:
                    m["mrr"] += 1.0 / rank
                    if rank <= 1: m["h1"] += 1
                    if rank <= 3: m["h3"] += 1
                    if rank <= 5: m["h5"] += 1
                    if rank <= 10: m["h10"] += 1

                row_res["modes"][mode] = {
                    "queries": queries,
                    "rank": rank,
                    "rewrite_s": round(dur, 3),
                    "tokens": tokens,
                }
                print(f"  {mode:<12}: rank={rank or '>10':<3} | rew_time={dur:.2f}s | queries={queries}")

            out_f.write(json.dumps(row_res, ensure_ascii=False) + "\n")
            out_f.flush()

    await pipe.aclose()
    out_f.close()

    # Read back all rows from file to compute final comprehensive metrics
    all_rows = [json.loads(line) for line in out_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    N = len(all_rows)
    print("\n" + "=" * 78)
    print(f"FINAL BENCHMARK RESULTS (N={N} hard questions):")
    print(f"{'Mode':<14} | {'Hit@1':<8} | {'Hit@3':<8} | {'Hit@5':<8} | {'Hit@10':<8} | {'MRR':<8} | {'Avg Sec':<8}")
    print("-" * 78)
    for mode in modes:
        h1_cnt = sum(1 for r in all_rows if r["modes"][mode]["rank"] == 1)
        h3_cnt = sum(1 for r in all_rows if r["modes"][mode]["rank"] is not None and r["modes"][mode]["rank"] <= 3)
        h5_cnt = sum(1 for r in all_rows if r["modes"][mode]["rank"] is not None and r["modes"][mode]["rank"] <= 5)
        h10_cnt = sum(1 for r in all_rows if r["modes"][mode]["rank"] is not None and r["modes"][mode]["rank"] <= 10)
        mrr_val = sum((1.0 / r["modes"][mode]["rank"]) if r["modes"][mode]["rank"] is not None else 0 for r in all_rows) / N
        avg_s = sum(r["modes"][mode]["rewrite_s"] for r in all_rows) / N

        h1 = f"{h1_cnt/N*100:.1f}% ({h1_cnt})"
        h3 = f"{h3_cnt/N*100:.1f}% ({h3_cnt})"
        h5 = f"{h5_cnt/N*100:.1f}% ({h5_cnt})"
        h10 = f"{h10_cnt/N*100:.1f}% ({h10_cnt})"
        mrr = f"{mrr_val:.3f}"
        s_str = f"{avg_s:.2f}s"
        print(f"{mode:<14} | {h1:<8} | {h3:<8} | {h5:<8} | {h10:<8} | {mrr:<8} | {s_str:<8}")
    print("=" * 78)


if __name__ == "__main__":
    asyncio.run(main())
