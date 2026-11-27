"""Does one `agy` call answer several windows as well as one call per window?

The teacher host is a single-vCPU VPS: eight concurrent `agy` processes took the load average
to 9.8 and did not raise throughput at all, they only made every call slower. The way out is
fewer, bigger requests - K windows in one prompt - which is what this measures, and the
reason it needs measuring is that the failure we are buying data to fix is precisely a table
read across many columns: more windows in one context may cost exactly that skill.

The prompts are taken from a finished run's records, so each window is byte for byte the one
the builder built: only the header, the sibling blocks and the answer schema differ.

    uv run python labs/sft_batch_probe.py --run ~/.cache/ocrrag/sft/runs/20261103T140326Z-sft
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
import time

import httpx

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import sft_build

CITATION = re.compile(r"\[([0-9a-f]{16})\]")

HEADER = """Ниже {count} независимых заданий. Правила выше относятся к каждому из них по
отдельности; задания не связаны между собой и не ссылаются друг на друга.

Ответь JSON-объектом: {{"answers": [{{"task": номер задания, "answer": текст ответа,
"refusal": true если сведений нет}}, ...]}}. Ровно {count} элементов, порядок любой,
номера заданий - те, что указаны ниже."""

# The single-window schema is the plugin's own verdict shape: without a schema `agy` answers in
# prose and the shim, which expects `structured_output`, fails the call - the first run of this
# probe measured exactly that instead of measuring the teacher.
SCHEMA_ONE = {
    "type": "object",
    "properties": {"answer": {"type": "string"}, "refusal": {"type": "boolean"}},
    "required": ["answer", "refusal"],
    "additionalProperties": False,
}

SCHEMA = {
    "type": "object",
    "properties": {
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "task": {"type": "integer"},
                    "answer": {"type": "string"},
                    "refusal": {"type": "boolean"},
                },
                "required": ["task", "answer", "refusal"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["answers"],
    "additionalProperties": False,
}


def positives(run: pathlib.Path, limit: int) -> list[dict]:
    rows = [
        json.loads(line)
        for line in (run / "records.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    picked = [
        row
        for row in rows
        if row["meta"]["variant"] == "positive"
        and row.get("messages")
        and row["meta"].get("usable", True)
    ]
    return picked[:limit]


def batch_messages(rows: list[dict]) -> list[dict[str, str]]:
    system = rows[0]["messages"][0]["content"]
    blocks = []
    for index, row in enumerate(rows, 1):
        blocks.append(f"[Задание {index}]\n{row['messages'][1]['content']}")
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": HEADER.format(count=len(rows)) + "\n\n" + "\n\n".join(blocks)},
    ]


def single_messages(row: dict) -> list[dict[str, str]]:
    return list(row["messages"])


def ask(
    client: httpx.Client, url: str, messages: list[dict], schema: dict | None
) -> tuple[dict, float]:
    body: dict = {"model": "gemini-3.8-flash-high", "messages": messages, "temperature": 0.0}
    if schema:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "grounded_answer", "strict": True, "schema": schema},
        }
    started = time.perf_counter()
    response = client.post(url, json=body, timeout=900)
    seconds = time.perf_counter() - started
    response.raise_for_status()
    return response.json(), seconds


def parsed(content: str, count: int) -> list[dict] | None:
    """The plugin's own unwrap, then a tolerant search for the array."""
    body = sft_build_safe(content)
    if isinstance(body, dict) and "answers" in body:
        answers = body["answers"]
        return answers if isinstance(answers, list) else None
    return None


def sft_build_safe(content: str) -> dict | None:
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-z]*\n", "", text).rstrip("`").strip()
    try:
        found = json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            found = json.loads(text[start : end + 1])
        except ValueError:
            return None
    if isinstance(found, str):
        return sft_build_safe(found)
    return found if isinstance(found, dict) else None


def window_ids(prompt: str) -> set[str]:
    return set(CITATION.findall(prompt))


def main() -> int:
    parser = argparse.ArgumentParser(prog="sft_batch_probe", description=__doc__.splitlines()[0])
    parser.add_argument("--run", required=True, type=pathlib.Path)
    parser.add_argument("--limit", type=int, default=12)
    parser.add_argument("--url", default="http://127.0.0.1:8110/v1/chat/completions")
    parser.add_argument("--sizes", default="1,4", help="comma separated batch sizes")
    args = parser.parse_args()

    rows = positives(args.run.expanduser(), args.limit)
    print(f"samples: {len(rows)} positives from {args.run}")
    with httpx.Client() as client:
        for size in (int(part) for part in args.sizes.split(",") if part.strip()):
            groups = [rows[at : at + size] for at in range(0, len(rows), size)]
            correct = contaminated = missing = refused = 0
            started = time.perf_counter()
            seconds_total = 0.0
            for group in groups:
                messages = single_messages(group[0]) if size == 1 else batch_messages(group)
                schema = SCHEMA_ONE if size == 1 else SCHEMA
                try:
                    reply, seconds = ask(client, args.url, messages, schema)
                except httpx.HTTPError as error:
                    print(f"K={size}: group failed: {error}")
                    missing += len(group)
                    continue
                seconds_total += seconds
                content = (reply.get("choices") or [{}])[0].get("message", {}).get("content", "")
                body = sft_build_safe(content) or {}
                if size == 1:
                    answers = [
                        {"task": 1, "answer": body.get("answer"), "refusal": body.get("refusal")}
                    ]
                else:
                    answers = body.get("answers") if isinstance(body.get("answers"), list) else []
                    if not answers:
                        print(f"K={size}: {seconds:.1f}s NO ARRAY: {content[:160]!r}")
                        missing += len(group)
                        continue
                for index, row in enumerate(group, 1):
                    found = next(
                        (item for item in answers if int(item.get("task", 0)) == index), None
                    )
                    if found is None:
                        missing += 1
                        continue
                    text = str(found.get("answer") or "")
                    if found.get("refusal") is True:
                        refused += 1
                    elif sft_build.fact_in(text, row["reference"]):
                        correct += 1
                    allowed = window_ids(row["messages"][1]["content"])
                    if set(CITATION.findall(text)) - allowed:
                        contaminated += 1
            wall = time.perf_counter() - started
            done = len(rows) - missing
            print(
                f"K={size}: wall {wall:.0f}s, calls {len(groups)}, "
                f"{seconds_total / max(done, 1):.1f}s/sample, "
                f"fact {correct}/{done}, refused {refused}, "
                f"missing {missing}, contaminated {contaminated}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
