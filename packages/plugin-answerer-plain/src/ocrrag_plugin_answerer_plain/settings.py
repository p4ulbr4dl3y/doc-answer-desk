"""Settings for the single-shot answerer plugin. Frozen, closed, no environment reads."""

from __future__ import annotations

import json
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from ocrrag_core import ConfigError, Spec
from ocrrag_lib_answer import (
    JSON_INSTRUCTION,
    JSON_INSTRUCTION_THINKING,
    NATIVE_THINKING_INSTRUCTION,
    default_system_prompt,
    json_schema_body,
)
from ocrrag_lib_fsutil import ensure_private_dir, modes_enforced, open_private
from pydantic import Field, model_validator


def served_system_prompt(settings: PlainSettings, *, thinking: bool | None = None) -> str:
    """The exact system message this mode sends, so nothing else can reconstruct it differently.

    The dataset builder used to rebuild the prompt from a spec key of its own and, when the key was
    absent, silently sent "" - 1356 paid answers were produced without the rules that production
    sends. A single function that owns the decision makes that class of drift impossible: whoever
    needs the prompt asks for it with the same settings the answerer uses.
    """
    if settings.system_prompt:
        return settings.system_prompt
    is_thinking = (
        (settings.thinking == "on" or settings.json_thinking) if thinking is None else thinking
    )
    is_json = (
        settings.json_verdict
        or settings.json_thinking
        or settings.native_thinking
        or settings.thinking != "off"
    )
    prompt = default_system_prompt(is_json)
    if settings.native_thinking:
        return prompt + NATIVE_THINKING_INSTRUCTION
    if is_thinking:
        return prompt + JSON_INSTRUCTION_THINKING
    if is_json:
        return prompt + JSON_INSTRUCTION
    return prompt


class _ResponseFormatDict(dict[str, Any]):
    def __init__(self, data: dict[str, Any], settings: PlainSettings) -> None:
        super().__init__(data)
        self._settings = settings

    def __call__(self, *, thinking: bool | None = None) -> dict[str, Any]:
        return self._settings.get_response_format(thinking=thinking)


class PlainSettings(Spec):
    """Connection to an OpenAI-compatible `/v1/chat/completions`, no tools offered.

    The plugin owns its window: `max_hits` blocks of at most `max_hit_chars`, the whole
    fragment text under `max_context_chars`, and dialogue history under
    `max_history_tokens`. There is no step or tool budget - one retrieval, one answer.
    """

    base_url: str = "http://127.0.0.1:8081"
    model: str = "LFM3-1.7B"
    headers: dict[str, str] = Field(default_factory=dict)
    # Provider switches with no OpenAI-schema field, same escape hatch as the agent's:
    # mandatory body fields win, so a caller cannot smuggle a different model here.
    extra_body: dict[str, Any] = Field(default_factory=dict)
    # Structured verdict: the provider returns `{"answer": ..., "refusal": bool}` (its
    # `response_format` travels in `extra_body`). A refusal then stops depending on a text
    # marker the model may forget, and a refusal can never carry citations. Streaming is
    # off in this mode: raw JSON deltas are not an answer the listener can read.
    json_verdict: bool = False
    # Chain-of-thought thinking mode: "off" (fast single-pass), "on" (always think),
    # "auto" (data-driven two-pass verification).
    thinking: Literal["auto", "on", "off"] = "off"
    # Legacy flag for chain-of-thought thinking inside structured verdict schema:
    json_thinking: bool = False
    # Native model thinking in <think>...</think> tags followed by verdict JSON:
    # `{"refusal": ..., "answer": ...}`
    native_thinking: bool = False
    # Hold the decoder to the verdict schema instead of asking for it. Measured on the
    # adapter that was trained on prose targets: 0 of 12 replies were a verdict without
    # this, 11 of 12 with it - the shape stops depending on what the model learned. What it
    # does not buy is the judgement inside the fields: the same run agreed with the gold
    # label 7 of 12 times, against 8 of 12 for a model trained on verdicts. So this is a
    # serving guarantee, not a substitute for training, and it must never be the only
    # reason a run looks structured. Requires a server that speaks grammar-constrained
    # decoding (llama.cpp does); a provider that rejects the field is handled by the
    # fallback client, which drops it and reads the text marker.
    json_schema: bool = False
    # Card recommendation for non-thinking mode. `0.0` is greedy decoding, which the Qwen3
    # card warns against (degradation and endless repetitions); a spec that says nothing
    # gets the value the model was published with, not the cheapest one.
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    # A 1.7B model keeps talking past `stop` instructions; the ceiling is the only brake.
    max_tokens: int = Field(default=400, ge=1)
    timeout_s: float = Field(default=120.0, gt=0)
    api_key: str = ""
    retry_attempts: int = Field(default=2, ge=0)
    retry_backoff_s: float = Field(default=0.5, ge=0)
    # The reranker window is wider than what the model reads: twelve whole chunks still
    # leave room for history in a 32k window. Eight chunks lost the one table row that
    # held the asked number at rank 35, so the ceiling leaves slack for the tail.
    max_hits: int = Field(default=8, ge=1, le=40)
    # The chunker emits up to ~3200 chars per chunk, so 3200 shows a whole fragment.
    max_hit_chars: int = Field(default=3200, ge=200)
    max_context_chars: int = Field(default=24000, ge=500)
    # `0` is the production invariant, not a perf choice: one question, one answer. A
    # spec that says nothing must not silently pull dialogue into the prompt - a lab that
    # wants follow-up context asks for it by number.
    max_history_tokens: int = Field(default=0, ge=0)
    # Empty means "the default for the served mode"; a configured prompt wins, and then the
    # caller owns matching the mode it asked for.
    system_prompt: str = ""
    # Diagnostic sink: one JSONL record per turn, same shape as the agent's trace, so two
    # modes can be compared line by line. Not part of the pipeline hash. The file holds
    # prompts and answers, so it is created 0600 and a group/world-writable parent
    # directory is refused at setup (F-12).
    trace_path: str = ""

    @model_validator(mode="before")
    @classmethod
    def _migrate_json_thinking(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if data.get("json_thinking") and not data.get("thinking"):
                data["thinking"] = "on"
            elif data.get("thinking") == "on" and not data.get("json_thinking"):
                data["json_thinking"] = True
        return data

    def get_response_format(self, *, thinking: bool | None = None) -> dict[str, Any]:
        """The `response_format` this mode sends, or an empty dict.

        `extra_body` wins when it carries one: it is the escape hatch for a provider whose
        schema differs from ours, and a typed field quietly overriding an explicit body would
        be the same class of bug as a prompt and a target disagreeing.
        """
        needs_schema = (self.json_verdict or self.json_thinking or self.thinking != "off") and (
            self.json_schema or self.thinking != "off"
        )
        if not needs_schema:
            return {}
        if "response_format" in self.extra_body:
            return {}
        is_thinking = (
            (self.thinking == "on" or self.json_thinking) if thinking is None else thinking
        )
        return {"response_format": json_schema_body(thinking=is_thinking)}

    @property
    def response_format(self) -> dict[str, Any]:
        return _ResponseFormatDict(self.get_response_format(), self)

    @model_validator(mode="after")
    def _native_thinking_needs_the_template_to_open_it(self) -> PlainSettings:
        """`native_thinking` promises `response` tags that `enable_thinking: false` suppresses.

        The pair is not a style choice: Qwen3's chat template omits the reasoning opener when
        `enable_thinking` is false, so a spec that asks for both sends a prompt demanding tags
        the template never opens. The answer then has no reasoning, while the trace and the
        step list say the thinking pass ran. Refusing at setup keeps that contradiction where
        someone can read it instead of leaving it inside a transcript that looks considered.
        """
        if not self.native_thinking:
            return self
        kwargs = self.extra_body.get("chat_template_kwargs")
        if isinstance(kwargs, dict) and kwargs.get("enable_thinking") is False:
            raise ValueError(
                "native_thinking=true needs enable_thinking unset or true: the Qwen3 chat "
                "template drops the reasoning opener when enable_thinking is false, so the "
                "prompt would ask for  tags the template never opens"
            )
        return self

    @model_validator(mode="after")
    def _headers_are_single_line(self) -> PlainSettings:
        for name, value in self.headers.items():
            if "\r" in name or "\n" in name or "\r" in value or "\n" in value:
                raise ValueError(f"header {name!r} must not contain line breaks")
        return self


# Trace sink (F-12): the file holds prompts and answers, so it is 0600 and a shared
# parent directory is refused at setup. It lives next to `trace_path` rather than in
# the answerer so the god-file gate (`make size`) keeps holding on `answerer.py`.
_TRACE_LOCK = threading.Lock()


def checked_trace_path(raw: str) -> None:
    """Refuse a trace in a shared directory at startup, not after leaking prompts.

    A parent directory writable by group or others is shared by definition (`/tmp` is
    1777): refusing it is the same fail-closed rule the auth bind check applies to
    secrets. A missing parent is created 0700 on the first write, so only an existing
    shared directory refuses.
    """
    if not raw:
        return
    parent = Path(raw).expanduser().parent
    try:
        mode = parent.stat().st_mode
    except OSError:
        return
    # On Windows the bits are always 0777 and say nothing: the profile's ACL decides.
    if mode & 0o022 and modes_enforced():
        raise ConfigError(
            f"trace_path directory {parent} is group/world-writable; "
            "traces hold prompts and answers, point trace_path at a private directory"
        )


def append_trace(path: Path, record: Mapping[str, Any]) -> None:
    """One line per turn, written whole to a 0600 file; `OSError` is the caller's to report."""
    line = json.dumps(record, ensure_ascii=False) + "\n"
    ensure_private_dir(path.parent)
    # `open_private` also tightens a pre-existing 0644 trace left by an older version.
    with _TRACE_LOCK, open_private(path, "a", encoding="utf-8") as file:
        file.write(line)
