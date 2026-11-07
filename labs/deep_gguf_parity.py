"""Does llama.cpp see the prompt we trained on?

The stand measures a Q4_K_M GGUF, but the SFT run measured a `transformers` prompt. llama.cpp
renders the chat template with its own engine (`minja`), not Jinja2, and it decides for itself
whether a flag like `enable_thinking: false` reaches the template. Either difference makes the
stand a measurement of a prompt nobody trained on - and the numbers would look plausible, which
is the expensive part. The same class of bug already cost a row in the renderer parity gate:
Jinja wrote `D\\u0026O` where `transformers` wrote `D&O`, ten tokens apart on one row of forty.

So before any eval: send the same rows to the server and compare `usage.prompt_tokens` with the
count `transformers` gives for the same messages, tools and `chat_template_kwargs`. A template
that differs anywhere almost always changes the token count (that is what caught the `tojson`
bug), and a count that matches on all 288 rows is the cheapest evidence available.

    python labs/deep_gguf_parity.py --endpoint http://127.0.0.1:8081 \
        --rows ~/.cache/ocrrag/sft/dataset/deep-v2/val.jsonl
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
import urllib.request

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))


def served_tokens(endpoint: str, row: dict, kwargs: dict) -> int:
    """Prompt tokens as the server counted them, not as we hope it counted them."""
    body = {
        "messages": row["prompt"],
        "tools": row.get("tools"),
        "chat_template_kwargs": kwargs,
        "max_tokens": 1,
        "temperature": 0.0,
    }
    request = urllib.request.Request(
        f"{endpoint.rstrip('/')}/v1/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=900) as response:
        payload = json.loads(response.read())
    return int(payload["usage"]["prompt_tokens"])


def our_tokens(tokenizer, row: dict, kwargs: dict) -> tuple[int, int]:
    """What `transformers` counts, with and without the leading special token.

    The trainer tokenizes with `add_special_tokens=False`; a server that prepends BOS is off by
    exactly one and is not a template difference. Any other gap is.
    """
    text = tokenizer.apply_chat_template(
        row["prompt"],
        tools=row.get("tools"),
        tokenize=False,
        add_generation_prompt=True,
        **kwargs,
    )
    return (
        len(tokenizer(text, add_special_tokens=False)["input_ids"]),
        len(tokenizer(text, add_special_tokens=True)["input_ids"]),
    )


def main() -> int:
    parser = argparse.ArgumentParser(prog="deep_gguf_parity", description=__doc__.splitlines()[0])
    parser.add_argument("--rows", required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--model", default="LiquidAI/LFM3-1.7B")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    import transformers

    tokenizer = transformers.AutoTokenizer.from_pretrained(args.model, trust_remote_code=True)
    lines = pathlib.Path(args.rows).read_text().splitlines()
    rows = [json.loads(line) for line in lines if line.strip()]
    if args.limit:
        rows = rows[: args.limit]

    exact = bos = wrong = 0
    failures: list[str] = []
    for row in rows:
        kwargs = row.get("chat_template_kwargs") or {}
        ours, ours_bos = our_tokens(tokenizer, row, kwargs)
        theirs = served_tokens(args.endpoint, row, kwargs)
        if theirs == ours:
            exact += 1
        elif theirs == ours_bos:
            bos += 1
        else:
            wrong += 1
            if len(failures) < 5:
                failures.append(
                    f"{row['meta']['id']}: сервер {theirs}, transformers {ours} "
                    f"(с BOS {ours_bos}), разница {theirs - ours:+d}"
                )

    # The kwargs probe: if `enable_thinking: false` never reaches the template, the stand runs a
    # thinking model while the SFT run trained a silent one. Same row, two flags, two counts.
    sample = rows[0]
    silent = served_tokens(args.endpoint, sample, {"enable_thinking": False})
    loud = served_tokens(args.endpoint, sample, {"enable_thinking": True})
    kwargs_honoured = silent != loud

    print(f"строк {len(rows)}: точно {exact}, с BOS {bos}, расходится {wrong}")
    print(
        f"chat_template_kwargs доходят до шаблона: {'да' if kwargs_honoured else 'НЕТ'} "
        f"({silent} против {loud} токенов)"
    )
    for line in failures:
        print(f"  {line}")
    ok = wrong == 0 and kwargs_honoured
    print("== паритет", "ПРОЙДЕН" if ok else "НЕ ПРОЙДЕН")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
