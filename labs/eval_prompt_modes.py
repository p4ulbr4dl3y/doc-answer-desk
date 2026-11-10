# ruff: noqa: E501, E402, ASYNC230, SIM115, E741
"""Empirical evaluation of prompt candidates across Fast (no-CoT) and Thinking (CoT) modes on Qwen3-1.7B.

Evaluates on a balanced 40-question golden slice from plain-corpus-v2 (dev):
- 15 refusal traps (must_refuse=True, tests near-miss hallucination resistance)
- 15 table questions (type: table, tests table cell grounding and citation)
- 10 fact/analytical questions (type: fact, tests exact extraction and synthesis)

Modes tested:
FAST MODE (thinking="off", JSON schema {"refusal": bool, "answer": str}):
- fast_baseline: current plain answerer prompt with JSON_INSTRUCTION
- fast_unified: universal evidence-sufficiency prompt without heuristics
- fast_strict: explicit closed-world grounding and period-isolation prompt

THINKING MODE (thinking="on", JSON schema {"thinking": str, "refusal": bool, "answer": str}):
- think_baseline: current JSON_INSTRUCTION_THINKING
- think_checklist: 3-step CoT checklist (intent -> evidence check -> verdict)
- think_fewshot: 3-step CoT checklist + 2 canonical neutral few-shot examples

CASCADE SIMULATION (thinking="auto"):
- cascade_baseline: fast_baseline -> escalate to think_baseline on refusal
- cascade_unified: fast_unified -> escalate to think_checklist on refusal
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import pathlib
import re
import sys
import time
from collections import Counter
from typing import Any

import httpx

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "labs"))
sys.path.insert(0, str(REPO_ROOT / "packages" / "core" / "src"))
sys.path.insert(0, str(REPO_ROOT / "packages" / "eval" / "src"))
sys.path.insert(0, str(REPO_ROOT / "packages" / "lib-answer" / "src"))

from ocrrag_core import Pipeline
from ocrrag_eval import build_registry
from ocrrag_eval.runner import load_spec_with_overrides
from ocrrag_lib_answer.citations import citation_markers
from ocrrag_lib_answer.tables import format_tables_for_prompt
from ocrrag_lib_answer.verdict import parse_verdict

_WORD = re.compile(r"\w+")


def calc_token_f1(pred_text: str, gold_text: str) -> float:
    if not gold_text:
        return 0.0
    gold = _WORD.findall(gold_text.lower())
    if not gold:
        return 0.0
    pred = _WORD.findall(pred_text.lower())
    if not pred:
        return 0.0
    overlap = sum((Counter(pred) & Counter(gold)).values())
    if not overlap:
        return 0.0
    precision = overlap / len(pred)
    recall = overlap / len(gold)
    return 2 * precision * recall / (precision + recall)


# --- JSON SCHEMAS ---

SCHEMA_FAST = {
    "type": "json_schema",
    "json_schema": {
        "name": "fast_verdict",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "refusal": {"type": "boolean"},
                "answer": {"type": "string"},
            },
            "required": ["refusal", "answer"],
            "additionalProperties": False,
        },
    },
}

SCHEMA_THINKING = {
    "type": "json_schema",
    "json_schema": {
        "name": "thinking_verdict",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "thinking": {"type": "string"},
                "refusal": {"type": "boolean"},
                "answer": {"type": "string"},
            },
            "required": ["thinking", "refusal", "answer"],
            "additionalProperties": False,
        },
    },
}

# --- PROMPT CANDIDATES ---

# A1. Baseline Fast
PROMPT_FAST_BASELINE = """Ты - ассистент по документам. Отвечай на языке вопроса.

Ответ:
- Опирайся только на фрагменты ниже. Поиска нет: используй всё, что видно.
- Начинай сразу с ответа. 1-4 предложения: без вступлений, без пересказа вопроса, без рассуждений.
- Каждый факт подкрепляй id фрагмента в квадратных скобках: [3f9c1d2e7b6a4c50]. Не выдумывай id.
- Числа, даты, суммы, проценты и единицы переноси дословно: не округляй, не пересчитывай.

Как заполнять refusal (важно):
- refusal: true - когда в фрагментах нет точного ответа: другой год/период, другая дата, другая редакция или категория. Запрещено отвечать цифрой другого года!
- В ответе с refusal: true не ставь ссылок вида [id].
- Значение refusal: false ставь ТОЛЬКО когда в фрагментах есть точный ответ на вопрос.

Формат ответа: один JSON-объект без markdown и без пояснений:
{"refusal": <true или false>, "answer": "<ответ со ссылками [id], либо краткая причина отказа>"}"""

# A2. Unified Zero-Heuristic Fast
PROMPT_FAST_UNIFIED = """Ты — аналитический ассистент по официальным документам. Отвечай строго на языке вопроса.
Твой единственный источник истины — фрагменты ниже. Внешние знания и домыслы отключены.

Правила свидетельств и фактов:
- Исходные числа, даты, суммы, проценты, единицы и коды строк переноси строго дословно.
- Каждый приводимый факт или исходную цифру подкрепляй ссылкой на фрагмент: [chunk_id].
- Если в вопросе запрошен конкретный период, дата или категория, а во фрагментах данные только о другом периоде/объекте — прямых свидетельств нет: сразу ставь refusal: true.
- При сравнении или сопоставлении — сначала приведи точные значения из фрагментов с цитатами, затем вывод.
- Если во фрагментах нет прямого ответа на вопрос — refusal: true, а в answer одна краткая фраза о том, чего не хватает, без цитат [id].
- Без вступительных слов, приветствий, рассуждений и повторения текста вопроса.

Формат ответа: строго один JSON-объект без markdown:
{"refusal": <true или false>, "answer": "<текст ответа со ссылками [id] или фраза отказа>"}
Порядок ключей: сначала "refusal", затем "answer"."""

# A3. Strict Grounding Fast
PROMPT_FAST_STRICT = """Ты — прецизионный экстрактор фактов из документов. Твой единственный источник данных — фрагменты ниже.
1. Все числа, даты, суммы и наименования переноси строго без изменений и без округлений.
2. Каждый факт подтверждай цитатой [chunk_id]. Запрещено указывать несуществующие id.
3. Логика отказа (refusal):
   - Если в вопросе указан один год/период, а в документе другой — ставь refusal: true. Запрещено подменять запрошенный период данными другого периода!
   - Если нужный показатель, субъект или графа отсутствуют — ставь refusal: true.
   - При отказе укажи в поле "answer" одну фразу без ссылок [id].
4. Значение refusal: false ставь ТОЛЬКО если найден прямой подтвержденный ответ.
5. Формат ответа строго JSON: {"refusal": bool, "answer": str}."""

# B1. Baseline Thinking
PROMPT_THINK_BASELINE = """Ты - ассистент по документам. Отвечай на языке вопроса.
Опирайся только на фрагменты ниже. Числа, даты, суммы переноси дословно.
Каждый факт подкрепляй id фрагмента в квадратных скобках: [chunk_id].
Если точного ответа на запрошенный год/условие нет — ставь refusal: true, в answer одну фразу без [id].

Формат ответа: один JSON-объект без markdown и без пояснений вне JSON:
{"thinking": "<краткий анализ: проверка года, дат, субъектов и колонок таблицы>", "refusal": <true или false>, "answer": "<ответ со ссылками [id], либо краткая причина отказа>"}
Порядок ключей: сначала thinking, затем refusal, затем answer.
В thinking обязательно проверь: если в вопросе один год, а в фрагментах другой — зафиксируй несовпадение."""

# B2. Checklist Thinking
PROMPT_THINK_CHECKLIST = """Ты — аналитический ассистент по официальным документам. Отвечай строго на языке вопроса.
Твой единственный источник истины — фрагменты ниже. Внешние знания и домыслы отключены.

Правила фактов:
- Исходные числа, даты, суммы, проценты и коды переноси строго дословно.
- Каждый приводимый факт подкрепляй ссылкой на фрагмент: [chunk_id].
- При сопоставлении или сравнении — сначала укажи точные исходные значения из фрагментов с цитатами, затем вывод.
- При refusal: true — в answer одна краткая фраза о том, чего именно не хватает, без ссылок [id].
- Без вступлений, приветствий и повторения вопроса.

Формат ответа: строго один JSON-объект с анализом в поле "thinking":
{"thinking": "<анализ>", "refusal": <true или false>, "answer": "<текст ответа>"}
Порядок ключей: сначала "thinking", затем "refusal", затем "answer".

В поле "thinking" кратко выполни по шагам:
1. Суть вопроса: запрошенные периоды, даты, сущности, показатели или сравнение.
2. Проверка фрагментов: есть ли прямое подтверждение каждого элемента? Если период/сущность не та — зафиксируй несовпадение.
3. Вывод о достаточности свидетельств (достаточно -> refusal: false, нет -> refusal: true)."""

# B3. Few-Shot Checklist Thinking
PROMPT_THINK_FEWSHOT = (
    PROMPT_THINK_CHECKLIST
    + """

Пример точного факта:
{"thinking": "Запрошен размер пени. Во фрагменте [d:1] указано: 0.1% от суммы долга за день. Факт подтвержден.", "refusal": false, "answer": "Размер пени составляет 0.1% за каждый день просрочки [d:1]."}

Пример отказа (ловушка периода):
{"thinking": "В вопросе запрошен 2019 год. Во фрагменте [d:2] приведены данные только за 2024 год. Данных за 2019 год нет. Отказ.", "refusal": true, "answer": "Во фрагментах отсутствуют данные за 2019 год."}"""
)

CANDIDATES = {
    # Fast candidates
    "fast_baseline": {
        "prompt": PROMPT_FAST_BASELINE,
        "schema": SCHEMA_FAST,
        "thinking": False,
        "max_tokens": 400,
    },
    "fast_unified": {
        "prompt": PROMPT_FAST_UNIFIED,
        "schema": SCHEMA_FAST,
        "thinking": False,
        "max_tokens": 400,
    },
    "fast_strict": {
        "prompt": PROMPT_FAST_STRICT,
        "schema": SCHEMA_FAST,
        "thinking": False,
        "max_tokens": 400,
    },
    # Thinking candidates
    "think_baseline": {
        "prompt": PROMPT_THINK_BASELINE,
        "schema": SCHEMA_THINKING,
        "thinking": True,
        "max_tokens": 800,
    },
    "think_checklist": {
        "prompt": PROMPT_THINK_CHECKLIST,
        "schema": SCHEMA_THINKING,
        "thinking": True,
        "max_tokens": 800,
    },
    "think_fewshot": {
        "prompt": PROMPT_THINK_FEWSHOT,
        "schema": SCHEMA_THINKING,
        "thinking": True,
        "max_tokens": 800,
    },
}


def parse_response(content: str) -> tuple[str, bool, str, list[str]]:
    """Parse candidate response into (answer_text, refusal, thinking, citations)."""
    data = None
    try:
        data = json.loads(content)
    except Exception:
        verdict = parse_verdict(content)
        if verdict is not None:
            ans, ref = verdict
            return ans, ref, "", citation_markers(ans)
        return content, False, "", citation_markers(content)

    if isinstance(data, dict):
        thinking = str(data.get("thinking", ""))
        refusal = bool(data.get("refusal", False))
        answer = str(data.get("answer", ""))
        cites = citation_markers(answer)
        return answer, refusal, thinking, cites

    return content, False, "", citation_markers(content)


def build_user_message(query: str, hits: list[Any]) -> str:
    parts = []
    for h in hits:
        text = h.chunk.text
        text = format_tables_for_prompt(text)
        parts.append(f"[{h.chunk.id}]\n{text}")
    context_str = "\n\n".join(parts)
    return f"Фрагменты:\n{context_str}\n\nВопрос: {query}"


async def call_qwen(
    client: httpx.AsyncClient,
    endpoint: str,
    system_prompt: str,
    user_prompt: str,
    response_format: dict,
    max_tokens: int,
) -> tuple[str, float, int]:
    body = {
        "model": "Qwen3-1.7B",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
        "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": response_format,
    }
    for attempt in range(1, 4):
        try:
            t0 = time.monotonic()
            resp = await client.post(
                f"{endpoint.rstrip('/')}/v1/chat/completions", json=body, timeout=60.0
            )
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


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--spec", default="configs/experiments/retrieval-v2/corpus-v2-prod-hybrid-rerank-qwen3.yaml"
    )
    parser.add_argument("--endpoint", default="http://127.0.0.1:8085")
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--out", default="docs/experiments/2026-11-10-qwen3-prompt-modes.jsonl")
    args = parser.parse_args()

    # Load dev questions and labels
    rows = [json.loads(l) for l in open("data/golden/plain-corpus-v2.jsonl") if l.strip()]
    labels = json.load(open("data/golden/plain-corpus-v2.labels.json"))

    # Balance 40 items: 15 refusal traps, 15 tables, 10 facts
    refusals, tables, facts = [], [], []
    for r in rows:
        if r.get("split") != "dev":
            continue
        qid = r["id"]
        lbl = labels.get(qid, {})
        q_type = r.get("type")
        item = (r, lbl)
        if q_type == "refusal" and len(refusals) < 15:
            refusals.append(item)
        elif q_type == "table" and lbl.get("gold_chunks") and len(tables) < 15:
            tables.append(item)
        elif q_type == "fact" and lbl.get("gold_chunks") and len(facts) < 10:
            facts.append(item)

    if args.limit and args.limit < 40:
        n_ref = max(1, int(args.limit * 0.375))
        n_tbl = max(1, int(args.limit * 0.375))
        n_fct = max(1, args.limit - n_ref - n_tbl)
        test_set = refusals[:n_ref] + tables[:n_tbl] + facts[:n_fct]
    else:
        test_set = refusals[:15] + tables[:15] + facts[:10]
    print(
        f"Selected balanced evaluation set: {len(test_set)} questions ({len(refusals)} refusals, {len(tables)} tables, {len(facts)} facts)."
    )

    # Build Pipeline for retrieval
    reg = build_registry(smoke=False)
    spec = load_spec_with_overrides(args.spec)
    pipe = await Pipeline.build(spec, reg)
    pipe.namespace = "ocrrag-plain-corpus-v2_uocr2-q4km-ru-v2-20261106_giga_1024_ee02cd22"

    out_file = pathlib.Path(args.out)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    done_ids = set()
    if out_file.exists():
        for line in out_file.read_text(encoding="utf-8").splitlines():
            if line.strip():
                with contextlib.suppress(Exception):
                    done_ids.add(json.loads(line).get("id"))
    print(f"Already evaluated: {len(done_ids)} questions. Resuming...")
    out_f = open(out_file, "a", encoding="utf-8")

    async with httpx.AsyncClient() as http_client:
        for idx, (item, lbl) in enumerate(test_set, start=1):
            qid = item["id"]
            if qid in done_ids:
                continue

            query = item["query"]
            q_type = item.get("type")
            must_refuse = bool(item.get("must_refuse", q_type == "refusal"))
            gold_chunks = lbl.get("gold_chunks", [])
            gold_set = set(gold_chunks)
            ref_ans = item.get("reference_answer", "")

            print(
                f"\n[{idx}/{len(test_set)}] {qid} ({q_type}, must_refuse={must_refuse}): {query[:60]}..."
            )

            # 1. Retrieve top-8 hits with hybrid + rerank
            hits = await pipe.retrieve_many([query], k=8, anchor=query)
            user_msg = build_user_message(query, hits)

            row_record = {
                "id": qid,
                "type": q_type,
                "must_refuse": must_refuse,
                "gold_chunks": gold_chunks,
                "reference_answer": ref_ans,
                "query": query,
                "candidates": {},
            }

            for c_name, c_cfg in CANDIDATES.items():
                content, dur, tokens = await call_qwen(
                    http_client,
                    args.endpoint,
                    c_cfg["prompt"],
                    user_msg,
                    c_cfg["schema"],
                    c_cfg["max_tokens"],
                )

                answer_text, refusal, thinking, citations = parse_response(content)

                # Correctness criteria
                correct = refusal if must_refuse else (not refusal and len(citations) > 0)

                # Citation metrics
                hit_gold = any(c in gold_set for c in citations) if gold_set else False

                # Token F1 against reference answer
                f1_val = calc_token_f1(answer_text, ref_ans) if (ref_ans and not refusal) else 0.0

                row_record["candidates"][c_name] = {
                    "refusal": refusal,
                    "correct": correct,
                    "hit_gold": hit_gold,
                    "token_f1": round(f1_val, 3),
                    "citations": citations,
                    "answer": answer_text[:120],
                    "thinking": thinking[:120] if thinking else "",
                    "seconds": round(dur, 2),
                    "tokens": tokens,
                }
                status_char = "OK" if correct else "FAIL"
                print(
                    f"  {c_name:<16}: [{status_char}] refusal={refusal:<5} | cite_hit={hit_gold} | f1={f1_val:.2f} | {dur:.2f}s | ans='{answer_text[:45]}...'"
                )

            # Cascade simulations
            # 1. Cascade Baseline (fast_baseline -> think_baseline on refusal)
            fast_b = row_record["candidates"]["fast_baseline"]
            if not fast_b["refusal"]:
                row_record["candidates"]["cascade_baseline"] = dict(fast_b)
            else:
                esc = row_record["candidates"]["think_baseline"]
                row_record["candidates"]["cascade_baseline"] = {
                    **esc,
                    "seconds": round(fast_b["seconds"] + esc["seconds"], 2),
                    "tokens": fast_b["tokens"] + esc["tokens"],
                }

            # 2. Cascade Unified (fast_unified -> think_checklist on refusal)
            fast_u = row_record["candidates"]["fast_unified"]
            if not fast_u["refusal"]:
                row_record["candidates"]["cascade_unified"] = dict(fast_u)
            else:
                esc = row_record["candidates"]["think_checklist"]
                row_record["candidates"]["cascade_unified"] = {
                    **esc,
                    "seconds": round(fast_u["seconds"] + esc["seconds"], 2),
                    "tokens": fast_u["tokens"] + esc["tokens"],
                }

            out_f.write(json.dumps(row_record, ensure_ascii=False) + "\n")
            out_f.flush()

    await pipe.aclose()
    out_f.close()

    # Aggregate & print summary table
    all_rows = [
        json.loads(l) for l in out_file.read_text(encoding="utf-8").splitlines() if l.strip()
    ]
    N = len(all_rows)
    all_candidate_names = [*list(CANDIDATES.keys()), "cascade_baseline", "cascade_unified"]

    print("\n" + "=" * 105)
    print(f"PROMPT CANDIDATES EVALUATION REPORT (N={N} balanced questions):")
    print(
        f"{'Candidate':<18} | {'Overall Acc':<11} | {'Refusal Trap':<12} | {'Table Acc':<10} | {'Fact Acc':<10} | {'Gold Cite':<9} | {'Avg Sec':<7}"
    )
    print("-" * 105)

    ref_rows = [r for r in all_rows if r["must_refuse"]]
    tbl_rows = [r for r in all_rows if r["type"] == "table"]
    fct_rows = [r for r in all_rows if r["type"] == "fact"]
    ans_rows = [r for r in all_rows if not r["must_refuse"]]

    for c_name in all_candidate_names:
        tot_acc = sum(1 for r in all_rows if r["candidates"][c_name]["correct"]) / N
        ref_acc = (
            sum(1 for r in ref_rows if r["candidates"][c_name]["correct"]) / len(ref_rows)
            if ref_rows
            else 0.0
        )
        tbl_acc = (
            sum(1 for r in tbl_rows if r["candidates"][c_name]["correct"]) / len(tbl_rows)
            if tbl_rows
            else 0.0
        )
        fct_acc = (
            sum(1 for r in fct_rows if r["candidates"][c_name]["correct"]) / len(fct_rows)
            if fct_rows
            else 0.0
        )
        gold_cite_rate = (
            sum(1 for r in ans_rows if r["candidates"][c_name]["hit_gold"]) / len(ans_rows)
            if ans_rows
            else 0.0
        )
        avg_dur = sum(r["candidates"][c_name]["seconds"] for r in all_rows) / N

        print(
            f"{c_name:<18} | {tot_acc * 100:5.1f}% ({int(tot_acc * N):02d}/{N}) | "
            f"{ref_acc * 100:5.1f}% ({int(ref_acc * len(ref_rows)):02d}/{len(ref_rows)}) | "
            f"{tbl_acc * 100:5.1f}% ({int(tbl_acc * len(tbl_rows)):02d}/{len(tbl_rows)}) | "
            f"{fct_acc * 100:5.1f}% ({int(fct_acc * len(fct_rows)):02d}/{len(fct_rows)}) | "
            f"{gold_cite_rate * 100:5.1f}%   | "
            f"{avg_dur:.2f}s"
        )
    print("=" * 105)


if __name__ == "__main__":
    asyncio.run(main())
