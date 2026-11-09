"""Evaluate the fallback query rewriter on the search benchmark.

Runs a single rewrite pass + MultiSearchFn fused retrieval against deep_env_server,
scoring Coverage on the exact same rows evaluated by deep_rollout_eval.py.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import pathlib
import sys
import time
import urllib.request
from typing import Any

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

from deep_env_client import Env  # noqa: E402
from deep_fact import fact_in  # noqa: E402
from ocrrag_plugin_answerer_rewrite.answerer import parse_rewrite_queries  # noqa: E402
from ocrrag_plugin_answerer_rewrite.settings import (  # noqa: E402
    DEFAULT_REWRITE_FEW_SHOT,
    DEFAULT_REWRITE_PROMPT,
)


def call_llm(
    endpoint: str,
    messages: list[dict[str, Any]],
    *,
    max_tokens: int = 128,
    temperature: float = 0.0,
) -> str:
    url = endpoint.rstrip("/")
    if not url.endswith("/v1"):
        url += "/v1"
    url += "/chat/completions"

    body = {
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read())
    return data["choices"][0]["message"].get("content") or ""


def extract_seen_ids(row: dict[str, Any]) -> list[str]:
    meta = row.get("meta") or {}
    if "window_ids" in meta:
        return list(meta["window_ids"])
    # Fallback: check prompt system message or user message
    for msg in row.get("prompt", []):
        content = msg.get("content") or ""
        if "Уже показанные chunk_id" in content:
            line = content.split("Уже показанные chunk_id")[1].split("\n")[0]
            clean = line.replace("(", "").replace(")", "").split(":")[-1]
            return [p.strip() for p in clean.split(",") if p.strip()]
    return []


def main() -> None:
    parser = argparse.ArgumentParser(description="Rewrite rollout eval")
    parser.add_argument("--rows", required=True)
    parser.add_argument("--endpoint", default="http://127.0.0.1:8081")
    parser.add_argument("--url", default="http://127.0.0.1:9101")
    parser.add_argument("--token-file", default="/tmp/env.token")
    parser.add_argument("--out", required=True)
    parser.add_argument("--num-queries", type=int, default=3)
    args = parser.parse_args()

    rows_path = pathlib.Path(args.rows).expanduser()
    out_path = pathlib.Path(args.out).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    rows = [json.loads(line) for line in rows_path.read_text().splitlines() if line.strip()]
    done_ids: set[str] = set()
    if out_path.exists():
        for line in out_path.read_text().splitlines():
            if line.strip():
                with contextlib.suppress(json.JSONDecodeError, KeyError, TypeError):
                    done_ids.add(json.loads(line).get("id"))

    env = Env.from_file(args.url, args.token_file)
    print(json.dumps({"health": env.health()}, ensure_ascii=False))

    results: list[dict[str, Any]] = []

    for idx, row in enumerate(rows, start=1):
        meta = row.get("meta") or {}
        row_id = meta.get("id") or f"row-{idx}"
        if row_id in done_ids:
            continue

        query = meta.get("query") or ""
        reference = meta.get("reference") or ""
        source_chunk_id = meta.get("source_chunk_id") or ""
        fact_elsewhere = bool(meta.get("fact_elsewhere"))
        fact_in_window = bool(meta.get("fact_in_window"))
        unanswerable = bool(meta.get("unanswerable"))
        seen_ids = extract_seen_ids(row)

        t0 = time.monotonic()
        messages: list[dict[str, Any]] = [{"role": "system", "content": DEFAULT_REWRITE_PROMPT}]
        for ex_user, ex_asst in DEFAULT_REWRITE_FEW_SHOT:
            messages.append({"role": "user", "content": ex_user})
            messages.append({"role": "assistant", "content": ex_asst})
        messages.append({"role": "user", "content": f"Вопрос: {query}"})

        raw_llm = call_llm(args.endpoint, messages, max_tokens=128)
        queries = parse_rewrite_queries(raw_llm, args.num_queries)
        if not queries:
            queries = [query]

        obs = env.call(queries, seen_ids=seen_ids, anchor=query, k=6)
        duration = round(time.monotonic() - t0, 2)

        has_fact = bool(reference) and fact_in(obs.text, reference)
        has_source = bool(source_chunk_id) and (source_chunk_id in obs.ids)
        coverage = has_fact or has_source

        res = {
            "id": row_id,
            "query": query,
            "queries": queries,
            "coverage": coverage,
            "fact_elsewhere": fact_elsewhere,
            "fact_in_window": fact_in_window,
            "unanswerable": unanswerable,
            "tool_calls": 1,
            "seconds": duration,
            "hits_count": len(obs.hits),
        }
        results.append(res)
        with out_path.open("a") as f:
            f.write(json.dumps(res, ensure_ascii=False) + "\n")

        print(
            f"{idx}/{len(rows)} cov={coverage} queries={len(queries)} "
            f"calls=1 {duration}s q='{queries[0][:40]}...'"
        )

    # Read back all results
    all_res = [json.loads(line) for line in out_path.read_text().splitlines() if line.strip()]
    with_fact = [r for r in all_res if r.get("fact_elsewhere")]
    cov_count = sum(1 for r in with_fact if r.get("coverage"))
    cov_rate = (cov_count / len(with_fact)) if with_fact else 0.0

    durations = [r.get("seconds", 0.0) for r in all_res]
    durations.sort()
    med_sec = durations[len(durations) // 2] if durations else 0.0

    report = {
        "mode": "rewrite",
        "total": len(all_res),
        "fact_elsewhere_total": len(with_fact),
        "coverage": round(cov_rate, 3),
        "covered_count": cov_count,
        "mean_tool_calls": 1.0,
        "median_seconds": med_sec,
    }
    print("\nFINAL REPORT:")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
