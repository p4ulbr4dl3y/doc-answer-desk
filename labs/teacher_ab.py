"""Is this provider good enough to be the teacher? Asked head-to-head on rows that already have one.

The teacher's job is not "write a nice answer". It is: answer from these eight fragments, cite the
chunk ids you used, and refuse when the fragments hold nothing. So the A/B scores exactly that,
and every metric is computable from the row itself - no OCR text, no gold file:

* JSON valid                       - the shape the served prompt asks for;
* verdict agrees with `meta.variant` - `refusal` rows must be refused, `positive` rows answered;
* citations are real              - every `[chunkid]` in the answer appears in the prompt;
* invented numbers                - figures in the answer that appear nowhere in the fragments.
  This is the metric the product cares about: an answer that invents "16,5%" is worse than a
  refusal, and it is invisible to any similarity score.

The stored Gemini answer is scored the same way and printed next to it, because a comparison
without the incumbent measured on the same rows is a demonstration, not an experiment.

Usage: python labs/teacher_ab.py <split.jsonl> <base_url> <model> <n_per_label> <out.json>
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request

CITATION = re.compile(r"\[([0-9a-f]{8,16})\]")
NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
# Numbers that are part of the task's own furniture rather than a claim about the document.
NOISE = {"12000", "3200", "8", "1", "2", "3", "4", "5", "6", "7"}


def post(base_url: str, model: str, key: str, messages: list[dict[str, str]]) -> dict[str, object]:
    body = json.dumps(
        {
            "model": model,
            "messages": messages,
            "max_tokens": 1200,
            "temperature": 0,
            "stream": False,
            # The provider is asked for JSON, not trusted to produce it: `json_schema` is on for the
            # served model and this is the same shape.
            "response_format": {"type": "json_object"},
            # deepseek-v4.1-flash thinks by default and puts the answer in `reasoning_content`,
            # leaving `content` null; the served spec turns it off for the same reason.
            "reasoning_effort": "none",
        }
    ).encode()
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.loads(response.read())


def verdict_of(text: str | None) -> tuple[str, bool | None]:
    """`content: null` is a failure to report, not a refusal to score."""
    if not text:
        return "", None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return text, None
    answer = str(parsed.get("answer", "")).strip()
    refusal = parsed.get("refusal")
    return answer, bool(refusal) if isinstance(refusal, bool) else None


def numbers(text: str) -> set[str]:
    found = set()
    for match in NUMBER.finditer(text):
        value = match.group(0).replace(",", ".").rstrip(".")
        if value and value not in NOISE:
            found.add(value)
    return found


def score(prompt: str, answer: str, refusal: bool | None, variant: str) -> dict[str, object]:
    prompt_numbers = numbers(prompt)
    answer_numbers = numbers(answer)
    cited = set(CITATION.findall(answer))
    known = set(CITATION.findall(prompt))
    return {
        "refusal": refusal,
        "verdict_ok": refusal == (variant == "refusal"),
        "citations": len(cited),
        "unknown_citations": len(cited - known),
        "numbers_grounded": len(answer_numbers & prompt_numbers),
        "numbers_invented": len(answer_numbers - prompt_numbers),
        "invented_values": sorted(answer_numbers - prompt_numbers)[:5],
    }


def main() -> int:
    split = sys.argv[1]
    base_url, model = sys.argv[2], sys.argv[3]
    per_label = int(sys.argv[4]) if len(sys.argv) > 4 else 10
    out = sys.argv[5] if len(sys.argv) > 5 else None
    key = os.environ.get("ANSWERER_API_KEY") or os.environ.get("A6API_KEY")
    if not key:
        raise SystemExit("ANSWERER_API_KEY is not set")

    with open(split, encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle]
    picked: dict[str, list[dict[str, object]]] = {"positive": [], "refusal": []}
    for row in rows:
        variant = row["meta"]["variant"]
        if variant in picked and len(picked[variant]) < per_label:
            picked[variant].append(row)

    tokens = {"prompt": 0, "completion": 0}
    report: list[dict[str, object]] = []
    for variant, items in picked.items():
        for row in items:
            # The export calls it `prompt` and keeps the served messages verbatim; `messages` is
            # what the same file looks like after a `trl` round-trip, and guessing wrong here sends
            # an empty conversation to a paid provider.
            messages = row.get("messages") or row["prompt"]
            response = post(base_url, model, key, messages)
            usage = response.get("usage") or {}
            tokens["prompt"] += int(usage.get("prompt_tokens") or 0)
            tokens["completion"] += int(usage.get("completion_tokens") or 0)
            text = response["choices"][0]["message"]["content"]
            answer, refusal = verdict_of(text)
            prompt = "\n".join(m["content"] for m in messages)
            mine = score(prompt, answer, refusal, variant)

            stored = row["completion"]
            stored_text = stored[0]["content"] if isinstance(stored, list) else str(stored)
            stored_answer, stored_refusal = verdict_of(stored_text)
            incumbent = score(prompt, stored_answer, stored_refusal, variant)
            report.append(
                {
                    "id": row["meta"]["id"],
                    "variant": variant,
                    "provider": mine,
                    "incumbent": incumbent,
                    "answer": answer[:400],
                }
            )

    def summarise(which: str) -> dict[str, object]:
        subset = [entry[which] for entry in report]
        count = len(subset)
        return {
            "rows": count,
            "verdict_ok": sum(bool(s["verdict_ok"]) for s in subset),
            "refused": sum(1 for s in subset if s["refusal"]),
            "unknown_citations": sum(int(s["unknown_citations"]) for s in subset),
            "numbers_grounded": sum(int(s["numbers_grounded"]) for s in subset),
            "numbers_invented": sum(int(s["numbers_invented"]) for s in subset),
        }

    result = {
        "model": model,
        "tokens": tokens,
        "provider": summarise("provider"),
        "incumbent": summarise("incumbent"),
        "rows": report,
    }
    print(
        json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=2, ensure_ascii=False)
    )
    for entry in report[:6]:
        print(entry["variant"], "|", json.dumps(entry["provider"], ensure_ascii=False))
        print("   ", entry["answer"][:200].replace("\n", " "))
    if out:
        with open(out, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
