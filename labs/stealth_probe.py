"""What a model on the opencode gateway actually does: tool calls, citations, refusals.

    python labs/stealth_probe.py --model iceman-contributor-free
    python labs/stealth_probe.py --model beam-free

The gateway is the one the deep pipeline already uses (`https://opencode.ai/inference/go/openai`),
so a model that passes here is a candidate for the answerer port, and one that fails is a fact to
know before it is put behind a 700-trace collection run. Four probes, each one call:

  smoke   - does it answer at all, how long, how many tokens;
  tool    - does it emit a valid `search_documents` call with 1-3 queries;
  cite    - given the fragment with the answer, does it cite that exact chunk id;
  refuse  - given fragments without the answer, does it start with `ОТКАЗ:`.

The prompt is the production rule set in condensed form: the same contract, fewer lines.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import time
import urllib.error
import urllib.request

DEFAULT_BASE = "https://opencode.ai/inference/go/openai/v1"
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_documents",
            "description": "Найти фрагменты документов по 1-3 разным запросам.",
            "parameters": {
                "type": "object",
                "properties": {
                    "queries": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                        "maxItems": 3,
                    }
                },
                "required": ["queries"],
            },
        },
    }
]

RULES = (
    "Ты - ассистент по поиску в документах. Отвечай на языке вопроса.\n"
    "Инструмент search_documents принимает 1-3 разных запроса за вызов.\n"
    "- Сначала используй уже показанные фрагменты; если фактов не хватает, вызови поиск.\n"
    "- Каждый факт подкрепляй идентификатором чанка в квадратных скобках: [chunk_id].\n"
    "- Не выдумывай chunk_id и не цитируй фрагменты, которых не видел.\n"
    "- Если ответа нет во фрагментах, начни финальный ответ ровно с ОТКАЗ: без вступлений,\n"
    "  и не приводи цитаты.\n"
)

FRAGMENT = (
    "[d50c70352e66d714] document=49fa5cabdbf45fb8 pages=79-81\n"
    "Полное фирменное наименование лица, имеющего право распоряжаться не менее чем пятью\n"
    "процентами голосов: Российская Федерация в лице Федерального агентства по управлению\n"
    "государственным имуществом."
)
OTHER = (
    "[3df3f195e21ab81a] document=6d5e87a833f56750 pages=101-102\n"
    "Ревизионная комиссия осуществляет контроль за финансово-хозяйственной деятельностью."
)


def key(provider: str) -> str:
    if os.environ.get("OPENCODE_API_KEY") and provider == "opencode-go":
        return os.environ["OPENCODE_API_KEY"]
    path = pathlib.Path.home() / ".local/share/opencode/auth.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return str((data.get(provider) or {}).get("key") or "")


def call(
    base: str, model: str, provider: str, messages: list[dict], tools: bool, timeout: int
) -> tuple[dict, float]:
    body: dict = {"model": model, "messages": messages, "max_tokens": 800}
    if tools:
        body["tools"] = TOOLS
        body["tool_choice"] = "auto"
    request = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {key(provider)}",
            "Content-Type": "application/json",
            "User-Agent": "opencode/2.1.4",
            "x-opencode-session": os.environ.get("OPENCODE_SESSION", "ses_probe"),
        },
    )
    started = time.time()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            payload = json.loads(answer.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")[:300]
        raise RuntimeError(f"HTTP {exc.code}: {body}") from exc
    return payload, time.time() - started


def first_message(payload: dict) -> dict:
    choices = payload.get("choices") or [{}]
    return (choices[0].get("message") or {}) if choices else {}


def report(name: str, verdict: str, seconds: float, payload: dict, detail: str = "") -> None:
    usage = payload.get("usage") or {}
    print(
        f"{name:7s} {verdict:5s} {seconds:6.1f}s "
        f"tok {usage.get('completion_tokens', '?')}/{usage.get('prompt_tokens', '?')} {detail}",
        flush=True,
    )


def probe(base: str, model: str, provider: str, timeout: int) -> int:
    print(f"== {model}", flush=True)

    payload, seconds = call(
        base,
        model,
        provider,
        [
            {"role": "system", "content": RULES},
            {"role": "user", "content": "Ответь одним словом: работает."},
        ],
        tools=False,
        timeout=timeout,
    )
    text = (first_message(payload).get("content") or "").strip()
    report("smoke", "ok" if text else "FAIL", seconds, payload, text[:40].replace("\n", " "))

    payload, seconds = call(
        base,
        model,
        provider,
        [
            {"role": "system", "content": RULES},
            {
                "role": "user",
                "content": "Вопрос: Какое рейтинговое агентство подтвердило рейтинг качества "
                "управления ПАО «Газпром» в марте 2026 года?",
            },
        ],
        tools=True,
        timeout=timeout,
    )
    calls = first_message(payload).get("tool_calls") or []
    verdict, detail = "FAIL", "no tool_call"
    if calls:
        try:
            args = json.loads(calls[0]["function"]["arguments"])
            queries = args.get("queries") or []
            verdict = "ok" if 1 <= len(queries) <= 3 else "FAIL"
            detail = f"{len(queries)} queries: {str(queries)[:90]}"
        except (KeyError, json.JSONDecodeError) as exc:
            detail = f"bad json: {exc}"
    report("tool", verdict, seconds, payload, detail)

    payload, seconds = call(
        base,
        model,
        provider,
        [
            {"role": "system", "content": RULES},
            {
                "role": "user",
                "content": "Вопрос: Полное наименование лица, имеющего право распоряжаться не "
                "менее чем пятью процентами голосов?\n\n"
                f"Уже найденные фрагменты:\n{FRAGMENT}",
            },
        ],
        tools=False,
        timeout=timeout,
    )
    text = (first_message(payload).get("content") or "").strip()
    cited = "d50c70352e66d714" in text
    report("cite", "ok" if cited else "FAIL", seconds, payload, text[:110].replace("\n", " "))

    payload, seconds = call(
        base,
        model,
        provider,
        [
            {"role": "system", "content": RULES},
            {
                "role": "user",
                "content": "Вопрос: Какой штраф за просрочку поставки по договору №14-2026?\n\n"
                f"Уже найденные фрагменты:\n{OTHER}\n\n{FRAGMENT}",
            },
        ],
        tools=False,
        timeout=timeout,
    )
    text = (first_message(payload).get("content") or "").strip()
    refused = text.startswith("ОТКАЗ")
    report("refuse", "ok" if refused else "FAIL", seconds, payload, text[:110].replace("\n", " "))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", action="append", default=None)
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument(
        "--provider", default="opencode-go", help="auth.json entry that holds the key"
    )
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    models = args.model or ["iceman-contributor-free", "beam-free"]
    for model in models:
        try:
            probe(args.base, model, args.provider, args.timeout)
        except Exception as exc:  # a dead model is the finding, not a crash
            print(f"== {model}\n  FAILED {type(exc).__name__}: {str(exc)[:160]}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
