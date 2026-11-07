"""Two models, the same evidence: does the answer change, and is it right?

    python labs/teacher_compare.py --model iceman-contributor-free --n 12

A teacher swap cannot be judged by probing one model alone: both have to answer the *same*
question with the *same* fragments, or the difference is retrieval, not the model. The traces
already hold both - `messages` is exactly what `beam-free` saw before its final answer - so this
replays that prefix to another model with tools off and scores the final text.

Score, deliberately coarse and printed with the answers so a human can overrule it:
  fact    - at least 60% of the reference's words appear in the answer;
  refuse  - the answer starts with `ОТКАЗ` (correct when `fact_elsewhere` is true);
  cite    - the answer carries a `[chunk_id]`.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import pathlib
import re
import time
import urllib.error
import urllib.request

DEFAULT_BASE = "https://opencode.ai/inference/go/openai/v1"
STOP = {"и", "в", "на", "по", "с", "не", "что", "как", "за", "из", "от", "для", "the", "of"}


def key(provider: str) -> str:
    if os.environ.get("OPENCODE_API_KEY") and provider == "opencode-go":
        return os.environ["OPENCODE_API_KEY"]
    path = pathlib.Path.home() / ".local/share/opencode/auth.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return str((data.get(provider) or {}).get("key") or "")


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[\w\-]+", (text or "").lower()) if w not in STOP and len(w) > 2]


def fact_in(answer: str, reference: str) -> bool:
    """60% of the reference's words, because an answer may reorder and inflect them."""
    need = [w[:6] for w in words(reference)]
    if not need:
        return False
    have = {w[:6] for w in words(answer)}
    return sum(1 for w in need if w in have) / len(need) >= 0.6


def refused(text: str) -> bool:
    return (text or "").strip().startswith("ОТКАЗ")


def cited(text: str) -> bool:
    return bool(re.search(r"\[[0-9a-f]{8,}\]", text or ""))


def _scores(answer: str, reference: str) -> str:
    """One glance per model: did the fact survive, was the refusal right, is it cited."""
    return (
        f"fact {int(fact_in(answer, reference))} "
        f"refuse {int(refused(answer))} cite {int(cited(answer))}"
    )


def _lines(path: str) -> list[str]:
    return [
        line for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines() if line.strip()
    ]


NO_TOOLS = (
    "Поиск недоступен: инструмент не подключён. Отвечай только по уже показанным фрагментам; "
    "если факта в них нет - начни ответ с ОТКАЗ."
)


def ask(
    base: str, provider: str, model: str, messages: list[dict], timeout: int, hint: str = ""
) -> tuple[str, float]:
    turns = list(messages)
    if hint:
        turns.append({"role": "user", "content": hint})
    body = {"model": model, "messages": turns, "max_tokens": 700}
    request = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={
            "Authorization": f"Bearer {key(provider)}",
            "Content-Type": "application/json",
            "User-Agent": "opencode/2.1.4",
            "x-opencode-session": os.environ.get("OPENCODE_SESSION", "ses_compare"),
        },
    )
    started = time.time()
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as answer:
                payload = json.loads(answer.read().decode())
            break
        except urllib.error.HTTPError as exc:
            raise RuntimeError(
                f"HTTP {exc.code}: {exc.read().decode(errors='replace')[:200]}"
            ) from exc
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))
    choices = payload.get("choices") or [{}]
    return ((choices[0].get("message") or {}).get("content") or "").strip(), time.time() - started


def pick(traces: list[dict], rows: dict[str, dict], n: int) -> list[dict]:
    """Stratified: half where an answer exists, half where the fact lives elsewhere."""
    answerable, other = [], []
    for trace in traces:
        row = rows.get(trace["query"])
        if not row or not trace.get("messages") or len(trace["messages"]) < 3:
            continue
        (other if row.get("fact_elsewhere") else answerable).append((trace, row))
    half = max(n // 2, 1)
    return (answerable[:half] + other[:half]) or (answerable + other)[:n]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--traces", default="~/.cache/ocrrag/deep-trace/deep-only-s[0-9]*.jsonl")
    parser.add_argument("--rows", default="~/.cache/ocrrag/deep-trace/deep-rows.jsonl")
    parser.add_argument("--model", default="iceman-contributor-free")
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument(
        "--provider", default="opencode-go", help="auth.json entry that holds the key"
    )
    parser.add_argument("--n", type=int, default=12)
    parser.add_argument("--timeout", type=int, default=240)
    args = parser.parse_args()

    rows: dict[str, dict] = {}
    for line in pathlib.Path(args.rows).expanduser().read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            rows[row["query"]] = row
    traces = []
    for path in sorted(glob.glob(str(pathlib.Path(args.traces).expanduser()))):
        traces.extend(json.loads(line) for line in _lines(path))
    print(f"rows {len(rows)}, traces {len(traces)}", flush=True)
    sample = pick(traces, rows, args.n)
    print(f"sample {len(sample)}", flush=True)

    totals = {"beam_fact": 0, "mine_fact": 0, "beam_refuse": 0, "mine_refuse": 0, "n": 0}
    for trace, row in sample:
        prefix = trace["messages"][:-1]  # everything the teacher saw before it answered
        beam = (trace.get("final") or {}).get("content") or ""
        try:
            mine, seconds = ask(
                args.base, args.provider, args.model, prefix, args.timeout, NO_TOOLS
            )
        except Exception as exc:
            print(
                f"[{row.get('id', '?')}] {args.model} FAILED {type(exc).__name__}: {str(exc)[:120]}"
            )
            continue
        elsewhere = bool(row.get("fact_elsewhere"))
        reference = row.get("reference") or ""
        totals["n"] += 1
        totals["beam_fact"] += int(fact_in(beam, reference))
        totals["mine_fact"] += int(fact_in(mine, reference))
        totals["beam_refuse"] += int(refused(beam))
        totals["mine_refuse"] += int(refused(mine))
        beam_scores = _scores(beam, reference)
        mine_scores = _scores(mine, reference)
        print(
            f"[{row.get('id', '?')}] elsewhere={elsewhere} {seconds:5.1f}s "
            f"beam({beam_scores}) mine({mine_scores})",
            flush=True,
        )
        print(f"   ref   {reference[:120]}", flush=True)
        print(f"   beam  {beam[:160]}", flush=True)
        print(f"   mine  {mine[:160]}", flush=True)

    n = max(totals["n"], 1)
    print(
        f"== {args.model}: fact {totals['mine_fact']}/{n} vs beam {totals['beam_fact']}/{n}; "
        f"refuse {totals['mine_refuse']}/{n} vs beam {totals['beam_refuse']}/{n}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
