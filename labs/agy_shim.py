"""`agy` behind an OpenAI-compatible endpoint, so the plugin asks Gemini without knowing it.

`agy` is an agent CLI, not a chat API: it takes one prompt, returns one JSON envelope, and
keeps its own agent prompt and tools on top. The dataset builder, however, must talk to it
through the *same* code path production uses - the `plain` plugin decides the prompt, the
window and the citation bookkeeping, and a second implementation of that would drift (it
already did once: 1356 paid answers were generated without production's rules). So this
shim translates `/v1/chat/completions` into one `agy` call and nothing else:

    plugin  --HTTP-->  shim  --ssh-->  agy -p ... --json-schema ... --output-format json

Three things the shim owns, because `agy` breaks three assumptions of the OpenAI shape:

* **the schema is enforced by `agy`, not by us**: `response_format.json_schema.schema`
  becomes a file on the remote side, and `--json-schema` makes `agy` return a validated
  `structured_output` instead of prose we would have to trust;
* **the answer can arrive double-encoded**: with a low reasoning effort `agy` fills
  `structured_output.answer` with another `{"answer": ..., "refusal": ...}` string. The
  plugin's `parse_verdict` would take that string as the answer, so it is unwrapped here;
* **an empty envelope is a failure, not data**: when a tool call is denied in headless
  mode `agy` still reports `status: SUCCESS` with an empty answer. That is a 502 so the
  client retries, never a row in the dataset.

Money: `agy` reports tokens and no price, so the usage block carries tokens and no `cost`
key at all. `None` is the honest value; `0` would claim the call was free, and that exact
lie hid $6.25 of spend in the cache once (see `sft_cache.py`).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

STATE = Path("~/.cache/ocrrag/agy").expanduser()
DEFAULT_HOST = "f1"
DEFAULT_MODEL = "gemini-3.8-flash-high"
# `none` is what the answerer sends in `reasoning_effort` to a provider that has no such
# thing; the nearest `agy` value is the cheapest one, not the default (High, ~80 s a call).
EFFORTS = {"none": "low", "minimal": "low", "low": "low", "medium": "medium", "high": "high"}
# `gemini-3.8-flash` exists only as `-low`, `-medium` and `-high`, and `agy` refuses
# `--model gemini-3.8-flash-high --effort low` ("conflicts with"). For that family the
# effort is part of the model *name*, so the shim rewrites the name instead of passing the
# flag; every other model (claude, gpt-oss) takes `--effort` as a separate switch.
EFFORT_SUFFIX = re.compile(r"^(?P<base>.+)-(?P<effort>low|medium|high)$")
# Only the outer object matters: `agy` puts its envelope on one line, and a warning line can
# sit above or below it, so the parser looks for the first JSON object with a `status` key.
ENVELOPE = re.compile(r"^\s*\{")


class AgyFailed(RuntimeError):
    """A call that produced no usable answer. Retryable: the caller must not store it."""


@dataclass
class Agy:
    """One `agy` call over ssh. Synchronous: the HTTP layer gives it a thread per request."""

    host: str = DEFAULT_HOST
    model: str = DEFAULT_MODEL
    effort: str = "medium"
    workdir: str = "/tmp/ocrrag-agy"
    timeout_s: float = 300.0
    # The shim's own `--effort` wins by default. The answerer sends `reasoning_effort: none`
    # because that is what its *serving* provider wants; a teacher asked to reason would be
    # silently downgraded to the cheapest model, which is the opposite of what a dataset
    # teacher is for. `--respect-body-effort` is the explicit way back.
    respect_body_effort: bool = False
    ssh: list[str] = field(default_factory=list)
    log_path: Path = STATE / "shim.jsonl"

    def __post_init__(self) -> None:
        if not self.ssh:
            # One ssh connection for the whole run: without multiplexing every call pays a
            # handshake (1.1 s), and 600 calls pay it 600 times.
            self.ssh = [
                "ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                "ControlMaster=auto",
                "-o",
                "ControlPath=~/.ssh/cm-ocrrag-agy",
                "-o",
                "ControlPersist=600",
            ]
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    # --- the call ---------------------------------------------------------

    def resolve(self, effort: str | None) -> tuple[str, str | None]:
        """The model and the `--effort` flag `agy` will accept for the effort we were asked."""
        wanted = EFFORTS.get(effort or "", self.effort)
        match = EFFORT_SUFFIX.match(self.model)
        if match:
            return f"{match.group('base')}-{wanted}", None
        return self.model, wanted

    def command(self, prompt: str, schema: Mapping[str, Any] | None, effort: str) -> str:
        """One shell line on the remote side; the prompt travels base64, never as quoting."""
        model, flag = self.resolve(effort)
        stamp = hashlib.sha256(prompt.encode()).hexdigest()[:16]
        workdir = self.workdir
        prompt_file = f"{workdir}/p.{stamp}.txt"
        parts = [
            f"d={workdir}",
            'mkdir -p "$d"',
            f"printf %s '{_b64(prompt)}' | base64 -d > '{prompt_file}'",
        ]
        schema_arg = ""
        if schema is not None:
            digest = hashlib.sha256(_json(schema).encode()).hexdigest()[:16]
            schema_file = f"{workdir}/s.{digest}.json"
            parts.append(f"printf %s '{_b64(_json(schema))}' | base64 -d > '{schema_file}'")
            schema_arg = f" --json-schema '{schema_file}'"
        # The cleanup must run even when `agy` fails, so the chain ends with `;`, not `&&`:
        # a prompt left on the remote disk is harmless, a lost exit code is not.
        chain = " && ".join(parts)
        return (
            f"{chain} && agy -p \"$(cat '{prompt_file}')\" --model {model}"
            f"{f' --effort {flag}' if flag else ''}"
            f" --disable-slash-commands{schema_arg} --output-format json;"
            f" rc=$?; rm -f '{prompt_file}'; exit $rc"
        )

    def ask(
        self, prompt: str, schema: Mapping[str, Any] | None = None, effort: str | None = None
    ) -> dict[str, Any]:
        """The validated envelope, or `AgyFailed` with the remote's own words."""
        started = time.time()
        command = self.command(prompt, schema, effort or self.effort)
        try:
            done = subprocess.run(
                [*self.ssh, self.host, command],
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
            )
        except subprocess.TimeoutExpired as exc:
            raise AgyFailed(f"agy timed out after {self.timeout_s:.0f}s") from exc
        seconds = time.time() - started
        envelope = _envelope(done.stdout)
        self._log(
            prompt,
            envelope,
            seconds,
            done.returncode,
            done.stderr,
            effort or self.effort,
            has_schema=bool(schema),
        )
        if envelope is None:
            detail = (done.stderr or done.stdout or "").strip().splitlines()
            raise AgyFailed(
                f"agy returned no envelope (rc={done.returncode}): "
                f"{detail[-1][:300] if detail else 'empty'}"
            )
        if envelope.get("status") != "SUCCESS":
            raise AgyFailed(
                f"agy status {envelope.get('status')}: {envelope.get('error', '')}"[:300]
            )
        denied = envelope.get("denied_actions") or []
        if denied:
            raise AgyFailed(f"agy needed a permission headless cannot grant: {denied}"[:300])
        return envelope

    def answer(
        self, prompt: str, schema: Mapping[str, Any] | None, effort: str | None = None
    ) -> tuple[str, bool, dict[str, Any]]:
        """`(answer, refusal, usage)` - what the plugin needs, from the envelope."""
        envelope = self.ask(prompt, schema, effort)
        block = envelope.get("structured_output")
        if not isinstance(block, dict):
            raise AgyFailed("agy returned no structured_output")
        answer = _unwrap(block.get("answer"))
        refusal = block.get("refusal")
        if not isinstance(answer, str) or not answer.strip():
            raise AgyFailed("agy returned an empty answer")
        if not isinstance(refusal, bool):
            raise AgyFailed(f"agy structured_output has no refusal flag: {_json(block)[:200]}")
        return answer.strip(), refusal, _usage(envelope)

    # --- the log ----------------------------------------------------------

    def _log(
        self,
        prompt: str,
        envelope: dict[str, Any] | None,
        seconds: float,
        code: int,
        stderr: str,
        effort: str,
        *,
        has_schema: bool,
    ) -> None:
        """Append-only, fsync per line: the pilot's numbers must survive a kill."""
        usage = _usage(envelope) if envelope else {}
        record = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "seconds": round(seconds, 2),
            "rc": code,
            "prompt_chars": len(prompt),
            "prompt_sha": hashlib.sha256(prompt.encode()).hexdigest()[:16],
            "model": self.model,
            # The effective model, because `--effort medium` renames `...-high` to `...-medium`:
            # a log that records only `self.model` says High while the teacher was Medium, and
            # provenance written from it is wrong in every row.
            "model_effective": self.resolve(effort)[0],
            "effort": effort,
            # Two accounts are served by two shims on two VPS; without the host in the log a
            # quota question ("which subscription spent that") has no answer.
            "host": self.host,
            "status": (envelope or {}).get("status"),
            "schema": has_schema,
            # `agy --effort low` re-asks the conversation to satisfy the schema and hands back
            # the verdict wrapped in a string. That is invisible in the content the plugin
            # sees once `_unwrap` has run, so the log has to carry it: the pilot's whole
            # question is how often the fallback fires.
            "nested": _nested((envelope or {}).get("structured_output")),
            "turns": (envelope or {}).get("num_turns"),
            "prompt_tokens": usage.get("prompt_tokens", 0),
            "completion_tokens": usage.get("completion_tokens", 0),
            "reasoning_tokens": usage.get("reasoning_tokens", 0),
            "answer_chars": len(
                str((envelope or {}).get("structured_output", {}).get("answer", ""))
            )
            if isinstance((envelope or {}).get("structured_output"), dict)
            else 0,
            "stderr_tail": stderr.strip().splitlines()[-1][:200] if stderr.strip() else "",
        }
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())


# --- translation helpers --------------------------------------------------


def prompt_from_messages(messages: Sequence[Mapping[str, Any]]) -> str:
    """One prompt out of the OpenAI list: the rules first, then the turn, then any history.

    `agy` adds its own agent prompt on top of whatever arrives here, so this cannot be the
    exact byte string production sends - but the *task* text is, which is what the answer
    depends on. The dataset records the messages the plugin built, not this concatenation.
    """
    system: list[str] = []
    rest: list[str] = []
    for message in messages:
        role = str(message.get("role") or "")
        content = message.get("content")
        text = content if isinstance(content, str) else _json(content)
        if role == "system":
            system.append(text)
        elif role == "user":
            rest.append(text)
        else:
            rest.append(f"{role}: {text}")
    return "\n\n".join(part for part in ("\n\n".join(system), "\n\n".join(rest)) if part)


def schema_of(body: Mapping[str, Any]) -> dict[str, Any] | None:
    """The JSON schema the caller asked to enforce, in either of the two shapes seen live."""
    shaped = body.get("response_format")
    if isinstance(shaped, dict):
        inner = shaped.get("json_schema")
        if isinstance(inner, dict) and isinstance(inner.get("schema"), dict):
            return inner["schema"]
        if isinstance(shaped.get("schema"), dict):
            return shaped["schema"]
    return None


def effort_of(body: Mapping[str, Any]) -> str | None:
    raw = body.get("reasoning_effort")
    return EFFORTS.get(str(raw)) if raw is not None else None


def _unwrap(answer: Any) -> Any:
    """`agy` sometimes nests the verdict inside `answer`; the plugin would take it literally."""
    for _ in range(3):
        if not isinstance(answer, str):
            return answer
        body = answer.strip()
        if not body.startswith("{"):
            return answer
        try:
            inner = json.loads(body)
        except ValueError:
            return answer
        if not isinstance(inner, dict) or "answer" not in inner:
            return answer
        answer = inner.get("answer")
        if isinstance(inner.get("refusal"), bool):
            # Keep both halves: the caller reads the flag from `structured_output`, and an
            # unwrapped answer without its flag would flip a refusal into an answer.
            return answer
    return answer


def _nested(block: Any) -> bool:
    """True when the verdict arrived as a JSON string inside `answer`."""
    if not isinstance(block, dict):
        return False
    answer = block.get("answer")
    if not isinstance(answer, str) or not answer.strip().startswith("{"):
        return False
    try:
        inner = json.loads(answer)
    except ValueError:
        return False
    return isinstance(inner, dict) and "answer" in inner


def _envelope(stdout: str) -> dict[str, Any] | None:
    """The first line that is a JSON object with a `status`; warnings are ignored."""
    for line in stdout.splitlines():
        if not ENVELOPE.match(line):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and "status" in data:
            return data
    return None


def _usage(envelope: Mapping[str, Any] | None) -> dict[str, Any]:
    """Token counters only. No `cost`: `agy` does not report money, and 0 would be a lie."""
    raw = (envelope or {}).get("usage")
    raw = raw if isinstance(raw, dict) else {}
    usage: dict[str, Any] = {
        "prompt_tokens": int(raw.get("input_tokens") or 0),
        "completion_tokens": int(raw.get("output_tokens") or 0),
        "total_tokens": int(raw.get("total_tokens") or 0),
    }
    if raw.get("thinking_tokens"):
        usage["completion_tokens_details"] = {"reasoning_tokens": int(raw["thinking_tokens"])}
    if raw.get("cache_read_tokens"):
        usage["prompt_tokens_details"] = {"cached_tokens": int(raw["cache_read_tokens"])}
    return usage


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


# --- the HTTP face --------------------------------------------------------


def make_handler(agy: Agy, model: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "ocrrag-agy-shim"

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write(f"{self.address_string()} {fmt % args}\n")

        def do_GET(self) -> None:
            if self.path.rstrip("/") in ("/healthz", "/v1/models", "/health"):
                body = (
                    {"object": "list", "data": [{"id": model, "object": "model"}]}
                    if "models" in self.path
                    else {"status": "ok", "model": model}
                )
                self._send(200, body)
                return
            self._send(404, {"error": {"message": f"no route {self.path}", "code": "NotFound"}})

        def do_POST(self) -> None:
            if not self.path.rstrip("/").endswith("/chat/completions"):
                self._send(404, {"error": {"message": f"no route {self.path}", "code": "NotFound"}})
                return
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                self._send(400, {"error": {"message": "body is not JSON", "code": "BadRequest"}})
                return
            messages = body.get("messages")
            if not isinstance(messages, list) or not messages:
                self._send(400, {"error": {"message": "no messages", "code": "BadRequest"}})
                return
            prompt = prompt_from_messages(messages)
            schema = schema_of(body)
            asked = effort_of(body) if agy.respect_body_effort else None
            try:
                answer, refusal, usage = agy.answer(prompt, schema, asked)
            except AgyFailed as exc:
                # 502, not 200: the client retries a 5xx and the builder records a failure,
                # so a silent empty row cannot enter the dataset.
                self._send(502, {"error": {"message": str(exc), "code": "AgyFailed"}})
                return
            content = _json({"answer": answer, "refusal": refusal}) if schema else answer
            self._send(
                200,
                {
                    "id": f"agy-{int(time.time() * 1000)}",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": content},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": usage,
                },
            )

        def _send(self, status: int, payload: Mapping[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    return Handler


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agy_shim", description=__doc__.splitlines()[0])
    parser.add_argument("--host", default=os.environ.get("AGY_HOST", DEFAULT_HOST))
    parser.add_argument("--model", default=os.environ.get("AGY_MODEL", DEFAULT_MODEL))
    parser.add_argument("--effort", default=os.environ.get("AGY_EFFORT", "medium"))
    parser.add_argument("--port", type=int, default=8110)
    parser.add_argument("--timeout", type=float, default=300.0, dest="timeout_s")
    parser.add_argument(
        "--respect-body-effort",
        action="store_true",
        dest="respect_body_effort",
        help="take `reasoning_effort` from the request instead of `--effort`",
    )
    args = parser.parse_args(argv)
    agy = Agy(
        host=args.host,
        model=args.model,
        effort=args.effort,
        timeout_s=args.timeout_s,
        respect_body_effort=args.respect_body_effort,
    )
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(agy, args.model))
    print(
        f"agy shim on http://127.0.0.1:{args.port}/v1 model={args.model} effort={args.effort} "
        f"host={args.host} log={agy.log_path}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


__all__ = [
    "Agy",
    "AgyFailed",
    "effort_of",
    "main",
    "make_handler",
    "prompt_from_messages",
    "schema_of",
]

if __name__ == "__main__":
    raise SystemExit(main())
