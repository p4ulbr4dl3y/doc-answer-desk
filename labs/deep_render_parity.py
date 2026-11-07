"""Do the renderer that trained the policy and the renderer that serves it agree byte for byte?

Two engines render the same row: `transformers` (`apply_chat_template`, which the dataset check,
the trainer and `deep_eval` use) and llama.cpp's own minja implementation behind
`/apply-template` (which the served artefact and `deep_rollout_eval --endpoint` use). They are
different codebases reading the same LFM3 template, and the template is not simple: it injects
`<tools>`, renders `tool_call` history as `<function=...>` blocks and decides where `<think>`
opens from `chat_template_kwargs`.

A divergence is not cosmetic. The eval would drive a prompt the policy never saw, the numbers
would describe a different artefact, and the GRPO claim "the environment is byte-identical to
the server" would be false in the one place nobody looks.

    bash labs/fb_stand.sh --check                    # a llama-server must answer on --url
    python labs/deep_render_parity.py --rows ~/.cache/ocrrag/sft/dataset/deep-v1/val.jsonl \
        --tokenizer ~/lfm3-deep/merged --url http://127.0.0.1:8080

Exit 0 when every row matches, 1 on the first mismatch (with the offset and both sides).
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib
import urllib.request


def applied(url: str, messages: list[dict], tools: list[dict] | None, kwargs: dict) -> str:
    body: dict = {"messages": messages}
    if tools:
        body["tools"] = tools
    if kwargs:
        body["chat_template_kwargs"] = kwargs
    request = urllib.request.Request(
        f"{url.rstrip('/')}/apply-template",
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read())["prompt"]


def first_diff(left: str, right: str) -> tuple[int, str, str]:
    index = next(
        (i for i, (a, b) in enumerate(zip(left, right, strict=False)) if a != b),
        min(len(left), len(right)),
    )
    return index, left[max(0, index - 70) : index + 90], right[max(0, index - 70) : index + 90]


def stratified(rows: list[dict], limit: int) -> list[dict]:
    """One row per shape, because a template breaks on a shape, not on a frequency.

    The shapes that matter here are what the stratum says (a fact in the window or not) and how
    much history the row carries - a final answer renders nothing like a fourth tool turn.
    """
    seen: collections.Counter[tuple] = collections.Counter()
    picked: list[dict] = []
    for row in rows:
        meta = row.get("meta") or {}
        key = (meta.get("fact_elsewhere"), len(row.get("prompt") or []))
        if seen[key]:
            continue
        seen[key] += 1
        picked.append(row)
        if limit and len(picked) >= limit:
            break
    return picked


def main() -> int:
    parser = argparse.ArgumentParser(prog="deep_render_parity", description=__doc__.splitlines()[0])
    parser.add_argument("--rows", required=True)
    parser.add_argument(
        "--tokenizer", required=True, help="dir with the run's tokenizer and chat_template.jinja"
    )
    parser.add_argument("--url", default="http://127.0.0.1:8080", help="llama-server")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(args.tokenizer, trust_remote_code=True)
    rows = [
        json.loads(line)
        for line in pathlib.Path(args.rows).expanduser().read_text().splitlines()
        if line.strip()
    ]
    picked = stratified(rows, args.limit)
    if not picked:
        print("no rows")
        return 1

    mismatches = 0
    for row in picked:
        messages = [dict(message) for message in row["prompt"]]
        kwargs = row.get("chat_template_kwargs") or {}
        local = tokenizer.apply_chat_template(
            messages, tools=row.get("tools"), add_generation_prompt=True, tokenize=False, **kwargs
        )
        served = applied(args.url, messages, row.get("tools"), kwargs)
        meta = row.get("meta") or {}
        label = f"fact_elsewhere={meta.get('fact_elsewhere')} turns={len(messages)}"
        if local == served:
            print(f"{label} len={len(local)} identical")
            continue
        mismatches += 1
        index, left, right = first_diff(local, served)
        print(f"{label} len={len(local)} vs {len(served)} MISMATCH at {index}")
        print(f"  transformers: {left!r}")
        print(f"  llama-server: {right!r}")

    print(f"rows={len(picked)} mismatches={mismatches}")
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
