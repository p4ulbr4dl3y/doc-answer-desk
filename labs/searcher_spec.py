"""Render the private searcher spec from `searcher_spec.tmpl.yaml`.

The key and the provider session are secrets, so the template is tracked and the rendered
file is not. Every other knob is in the template and visible in review.

    .venv/bin/python labs/searcher_spec.py \\
        --out ~/.cache/ocrrag/searcher/spec.yaml \\
        --trace ~/.cache/ocrrag/searcher/traces/fact-elsewhere.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import uuid

ROOT = pathlib.Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "labs" / "searcher_spec.tmpl.yaml"
AUTH = pathlib.Path(os.environ.get("OCRRAG_AUTH", "~/.pi/agent/auth.json")).expanduser()
DSN = "postgresql://yegor@127.0.0.1:5432/ocrrag"


def provider_key() -> str:
    for name in ("DEEP_KEY", "OPENCODE_API_KEY"):
        if os.environ.get(name):
            return os.environ[name]
    try:
        auth = json.loads(AUTH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    entry = auth.get("opencode-go") or {}
    return str(entry.get("key") or "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="searcher_spec", description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True)
    parser.add_argument("--trace", required=True)
    parser.add_argument("--dsn", default=os.environ.get("OCRRAG_DSN", DSN))
    parser.add_argument("--ns-table", default=os.environ.get("OCRRAG_NS_TABLE", "metal_chunks"))
    parser.add_argument("--corpus", default=os.environ.get("CORPUS", "doc2seek-distill"))
    parser.add_argument(
        "--corpus-version",
        default=os.environ.get("CORPUS_VERSION", "uocr2-q4km-ru-v2-20261106"),
    )
    parser.add_argument("--model", default=os.environ.get("DEEP_MODEL", "deepseek-v4.1-flash"))
    parser.add_argument(
        "--base-url",
        default=os.environ.get(
            "DEEP_BASE_URL", "https://opencode.ai/inference/go/openai/v1"
        ),
    )
    parser.add_argument("--effort", default=os.environ.get("DEEP_EFFORT", "low"))
    parser.add_argument("--session", default="")
    args = parser.parse_args(argv)

    key = provider_key()
    if not key:
        sys.stderr.write("searcher_spec: no deep key (DEEP_KEY, OPENCODE_API_KEY, auth.json)\n")
        return 2
    session = args.session or os.environ.get("OPENCODE_SESSION") or f"ses_{uuid.uuid4().hex}"
    out = pathlib.Path(args.out).expanduser()
    trace = pathlib.Path(args.trace).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    trace.parent.mkdir(parents=True, exist_ok=True)
    text = TEMPLATE.read_text(encoding="utf-8")
    replacements = {
        "__CORPUS__": args.corpus,
        "__CORPUS_VERSION__": args.corpus_version,
        "__DSN__": args.dsn,
        "__NS_TABLE__": args.ns_table,
        "__DEEP_BASE_URL__": args.base_url,
        "__DEEP_MODEL__": args.model,
        "__DEEP_KEY__": key,
        "__DEEP_SESSION__": session,
        "__DEEP_EFFORT__": args.effort,
        "__TRACE_PATH__": str(trace),
    }
    for needle, value in replacements.items():
        text = text.replace(needle, value)
    leftover = [needle for needle in replacements if needle in text]
    if leftover:
        sys.stderr.write(f"searcher_spec: unsubstituted placeholders: {leftover}\n")
        return 1
    out.write_text(text, encoding="utf-8")
    out.chmod(0o600)
    print(
        json.dumps(
            {
                "spec": str(out),
                "trace": str(trace),
                "model": args.model,
                "effort": args.effort,
                "dsn": args.dsn,
                "table": args.ns_table,
                "session": session,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
