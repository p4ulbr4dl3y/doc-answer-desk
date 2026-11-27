"""Two live specs on one Metal rig: `deepseek-v4.1-flash` and the local LFM3 adapter.

The rig itself (embedder :8098, reranker :8090) is `sft_rig`; this script only rewrites the
specs so the HTTP adapter can serve them. The specs keep the full stage list, OCR included:
`ocrrag-api` validates that an ingest pipeline is complete before it serves anything, and
`ocr: replay` is an entry point of `ocrrag_eval`, so it resolves without a custom launcher.

    uv run python labs/stand.py            # writes the specs, prints their paths
    uv run ocrrag-api --spec ~/.cache/ocrrag/stack/spec-deepseek.yaml --port 8000
    uv run ocrrag-api --spec ~/.cache/ocrrag/stack/spec-lfm3.yaml     --port 8002

The LFM3 variant serves exactly what the adapter was trained on: the same system prompt as
production (`served_system_prompt`), `json_verdict: true` and `enable_thinking: false`.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import sft_rig  # noqa: E402

OUT = Path("~/.cache/ocrrag/stack").expanduser()
# The answerer may be llama.cpp or an MLX server, and the second one takes its served name
# from the model path: a name it cannot match is a 400 that tries to fetch it from the Hub.
# Both halves are environment knobs for the same reason every other rig path is.
LFM3 = {
    "base_url": os.environ.get("MLX_ANSWER_URL", "http://127.0.0.1:8081"),
    "model": os.environ.get("MLX_ANSWER_MODEL", "LFM3-1.7B"),
}
# The window is a knob, not a constant (`lfm3_window.py`): the same two stands are written a
# second time with the window the customer's CPU can afford, so both can be measured.
NARROW = {"max_hits": 8, "max_hit_chars": 3200, "max_context_chars": 6000}


def _lfm3(answerer: dict[str, Any]) -> dict[str, Any]:
    """Swap the provider for the local server and drop every opencode-specific knob."""
    config = dict(answerer["config"])
    for key in ("api_key", "headers", "extra_body", "response_format", "repair_truncated"):
        config.pop(key, None)
    config.update(LFM3)
    # The adapter was trained with `enable_thinking: false` and a JSON verdict; the server
    # runs a chat template that honours both, so the served shape matches the training one.
    config["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
    config["json_verdict"] = True
    # The stand serves the shape it grades: with the grammar on, "did the model produce a verdict"
    # stops being a question the report can answer, and the numbers that matter (refusals, figures)
    # are read from the fields instead. Measured cost: the same 109 rows structure either way for a
    # trained adapter, so the grammar only changes the failure mode of an untrained one.
    config["json_schema"] = True
    config["max_tokens"] = 400
    # A spec with a single answerer must not declare a fallback, and `escalate_to` is a
    # string field: the key has to be absent, not null.
    return {**{k: v for k, v in answerer.items() if k != "escalate_to"}, "config": config}


def _windowed(stages: list[dict[str, Any]], knobs: dict[str, int]) -> list[dict[str, Any]]:
    """The same pipeline with a narrower answerer window: the shippable CPU shape."""
    return [
        {**stage, "config": {**stage.get("config", {}), **knobs}}
        if stage.get("port") == "answerer"
        else stage
        for stage in stages
    ]


def write(name: str, spec: dict[str, Any]) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / name
    path.write_text(yaml.safe_dump(spec, allow_unicode=True, sort_keys=False))
    path.chmod(0o600)
    return path


def main() -> int:
    rendered = yaml.safe_load(sft_rig.render_spec().read_text())
    base = rendered
    stages = base["stages"]
    answerers = [stage for stage in stages if stage.get("port") == "answerer"]
    primary = next(stage for stage in answerers if "id" not in stage)

    # Both answerers stay: the second one is only reachable by an explicit `escalation: auto`
    # request, so the spec keeps the escalation chain the experiment measured.
    deepseek = base
    lfm3_answerer = _lfm3(primary)
    # The local model is the whole point of the second spec: no escalation step behind it.
    lfm3 = {
        **base,
        "stages": [
            lfm3_answerer if stage is primary else stage
            for stage in stages
            if stage.get("port") != "answerer" or stage is primary
        ],
    }

    narrow_lfm3 = {**lfm3, "stages": _windowed(lfm3["stages"], NARROW)}
    narrow_deepseek = {**deepseek, "stages": _windowed(deepseek["stages"], NARROW)}

    for name, spec in (
        ("spec-deepseek.yaml", deepseek),
        ("spec-lfm3.yaml", lfm3),
        ("spec-lfm3-6k.yaml", narrow_lfm3),
        ("spec-deepseek-6k.yaml", narrow_deepseek),
    ):
        print(write(name, spec))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
