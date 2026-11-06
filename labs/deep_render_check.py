"""Render every deep sample through LFM3's chat template before any GPU hour is spent.

The template is not a formatter, it is part of the contract: it raises on a tool call whose
`arguments` is JSON text instead of a mapping, it merges consecutive tool messages, and it
decides what the model sees in the system prompt. A row that fails to render is a row the
trainer would crash on - at hour one of a GPU session, on a box that has no test runner.

It also measures the completion span: `completion_only_loss` masks everything before it, so
a completion that renders to nothing trains on nothing.

    uv run --with jinja2 python labs/deep_render_check.py \\
        --rows ~/.cache/ocrrag/sft/dataset/deep-v1/train.jsonl
"""

from __future__ import annotations

import argparse
import collections
import glob
import json
import pathlib
import re
from typing import Any

from jinja2.sandbox import ImmutableSandboxedEnvironment

# `{% generation %}` is a transformers-only block tag: it marks the span to train on and
# only transformers knows how to render it, so the check strips it.
GENERATION = re.compile(r"\{%-?\s*(?:end)?generation\s*-?%\}")


def template_path() -> pathlib.Path:
    pattern = str(
        pathlib.Path.home()
        / ".cache/huggingface/hub/models--LiquidAI--LFM3-1.7B/snapshots/*/chat_template.jinja"
    )
    paths = sorted(glob.glob(pattern))
    if not paths:
        raise SystemExit(f"no LFM3 chat template under {pattern}")
    return pathlib.Path(paths[-1])


def renderer(path: pathlib.Path):
    source = GENERATION.sub("", path.read_text(encoding="utf-8"))
    env = ImmutableSandboxedEnvironment()
    # Jinja's `tojson` escapes non-ASCII by default, transformers does not. Without this the
    # rendered text is longer than what the trainer sees (`\u0413...` for every Cyrillic
    # letter, ~20% of the tokens on a Russian corpus) and every length measured here is wrong.
    env.policies["json.dumps_kwargs"] = {"ensure_ascii": False}
    # ...and Jinja's `tojson` still escapes the HTML-dangerous characters it was built to
    # escape: `D&O` in a tool-call argument renders as `D\u0026O`, two tokens longer than what
    # `apply_chat_template` writes. The trainer sees the template's output, so the renderer has
    # to be the template's output too.
    env.filters["tojson"] = lambda value, **kw: json.dumps(value, ensure_ascii=False, **kw)

    def raise_exception(message: str) -> None:
        raise ValueError(message)

    env.globals["raise_exception"] = raise_exception
    return env.from_string(source)


def render(
    template: Any, messages: list[dict[str, Any]], tools: Any, kwargs: dict[str, Any]
) -> str:
    return template.render(messages=messages, tools=tools, add_generation_prompt=False, **kwargs)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", action="append", required=True)
    parser.add_argument("--template", default=None)
    args = parser.parse_args()

    paths: list[str] = []
    for pattern in args.rows:
        paths.extend(sorted(glob.glob(str(pathlib.Path(pattern).expanduser()))))
    rows = [
        json.loads(line)
        for path in paths
        for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    template = renderer(
        pathlib.Path(args.template).expanduser() if args.template else template_path()
    )

    sizes: list[int] = []
    spans: list[int] = []
    errors: collections.Counter[str] = collections.Counter()
    rendered = 0
    for row in rows:
        kwargs = row.get("chat_template_kwargs") or {}
        tools = row.get("tools")
        try:
            prompt = render(template, row["prompt"], tools, kwargs)
            full = render(template, row["prompt"] + row["completion"], tools, kwargs)
        except Exception as exc:
            errors[f"{type(exc).__name__}: {str(exc)[:120]}"] += 1
            continue
        rendered += 1
        sizes.append(len(full))
        spans.append(len(full) - len(prompt))
        if len(full) <= len(prompt):
            errors["completion_renders_to_nothing"] += 1
        # Prefix invariance is what lets the trainer tokenise prompt and completion separately
        # and still be sure the second starts where the first ends. If the template rewrites
        # anything before the last turn - a trailing newline, a reordered system block - the
        # trainer trains on tokens that never appeared in that order at serving time.
        if not full.startswith(prompt):
            errors["not_prefix_preserving"] += 1

    sizes.sort()
    spans.sort()
    print(f"rows {len(rows)} rendered {rendered}")
    if sizes:
        print(
            f"chars p50 {sizes[len(sizes) // 2]} p90 {sizes[int(len(sizes) * 0.9)]} max {sizes[-1]}"
        )
        print(f"completion chars p50 {spans[len(spans) // 2]} min {spans[0]} max {spans[-1]}")
    for reason, count in errors.most_common(6):
        print(f"  {count:4d}  {reason}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
