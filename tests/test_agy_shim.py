"""The agy shim: what the plugin asks, what Gemini answers, and where a call must fail.

The premise of the dataset is that the teacher is asked through the *same* code path as
production, so these tests pin the three places where the shim could quietly lie: the
prompt it assembles, the schema it enforces, and the envelope whose empty answer must be a
502 instead of a row.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import sys
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
FAKE_SSH = '''#!/usr/bin/env python3
"""Stands in for ssh: prints the envelope the test asked for, records the command."""
import json, os, sys
command = sys.argv[-1]
with open(os.environ["FAKE_SSH_LOG"], "a", encoding="utf-8") as handle:
    handle.write(command + "\\n")
sys.stdout.write(open(os.environ["FAKE_SSH_ENVELOPE"], encoding="utf-8").read())
sys.stderr.write(os.environ.get("FAKE_SSH_STDERR", ""))
sys.exit(int(os.environ.get("FAKE_SSH_RC", "0")))
'''


def _module() -> Any:
    spec = importlib.util.spec_from_file_location("agy_shim", ROOT / "labs" / "agy_shim.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # A dataclass module has to be reachable through `sys.modules`: `dataclasses` reads the
    # module dict while resolving annotations, and a bare `exec_module` leaves it unset.
    sys.modules["agy_shim"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def shim(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    module = _module()
    fake = tmp_path / "ssh"
    fake.write_text(FAKE_SSH, encoding="utf-8")
    fake.chmod(0o755)
    log = tmp_path / "commands.log"
    log.write_text("", encoding="utf-8")
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    monkeypatch.setenv("FAKE_SSH_ENVELOPE", str(tmp_path / "envelope.json"))

    def envelope(payload: dict[str, Any]) -> None:
        (tmp_path / "envelope.json").write_text(json.dumps(payload), encoding="utf-8")

    module.envelope = envelope
    module.commands = log
    module.agy = module.Agy(
        host="f1", model="gemini-3.8-flash-high", ssh=[str(fake)], log_path=tmp_path / "s.jsonl"
    )
    return module


def _ask(module: Any, body: dict[str, Any]) -> httpx.Response:
    server = module.ThreadingHTTPServer(
        ("127.0.0.1", 0), module.make_handler(module.agy, "gemini-3.8-flash-high")
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        return httpx.post(f"http://127.0.0.1:{port}/v1/chat/completions", json=body, timeout=10.0)
    finally:
        server.shutdown()
        server.server_close()


SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}, "refusal": {"type": "boolean"}},
    "required": ["answer", "refusal"],
    "additionalProperties": False,
}


def _body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": "gemini-3.8-flash-high",
        "reasoning_effort": "none",
        "messages": [
            {"role": "system", "content": "Правила: цитируй [id]."},
            {"role": "user", "content": "Вопрос: сколько стоит обучение?"},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "grounded_answer", "strict": True, "schema": SCHEMA},
        },
    }
    body.update(overrides)
    return body


def _envelope(answer: str, refusal: bool = False, **extra: Any) -> dict[str, Any]:
    payload = {
        "conversation_id": "x",
        "status": "SUCCESS",
        "response": "",
        "num_turns": 1,
        "structured_output": {"answer": answer, "refusal": refusal},
        "usage": {
            "input_tokens": 11561,
            "output_tokens": 249,
            "thinking_tokens": 0,
            "cache_read_tokens": 0,
            "total_tokens": 11810,
        },
    }
    payload.update(extra)
    return payload


def test_the_rules_go_first_and_the_question_last(shim: Any) -> None:
    prompt = shim.prompt_from_messages(
        [
            {"role": "system", "content": "Правила"},
            {"role": "user", "content": "Вопрос"},
        ]
    )
    assert prompt == "Правила\n\nВопрос"


def test_a_nested_verdict_is_unwrapped_before_the_plugin_sees_it(shim: Any) -> None:
    shim.envelope(_envelope('{"answer": "106 350 руб. [69cf807731df1d62]", "refusal": false}'))
    response = _ask(shim, _body())
    assert response.status_code == 200
    content = response.json()["choices"][0]["message"]["content"]
    assert json.loads(content) == {"answer": "106 350 руб. [69cf807731df1d62]", "refusal": False}


def test_an_empty_answer_is_a_502_and_never_a_row(shim: Any) -> None:
    shim.envelope(_envelope(""))
    response = _ask(shim, _body())
    assert response.status_code == 502
    assert "empty answer" in response.json()["error"]["message"]


def test_a_denied_tool_fails_the_call(shim: Any) -> None:
    shim.envelope(_envelope("что-то", denied_actions=[{"action": "command"}]))
    response = _ask(shim, _body())
    assert response.status_code == 502
    assert "permission" in response.json()["error"]["message"]


def test_the_schema_travels_to_agy_and_the_report_carries_no_price(shim: Any) -> None:
    shim.envelope(_envelope("106 350 [69cf807731df1d62]"))
    response = _ask(shim, _body())
    assert response.status_code == 200
    usage = response.json()["usage"]
    assert usage["prompt_tokens"] == 11561
    # No `cost` key at all: agy does not bill by token, and a 0 here would read as "free".
    assert "cost" not in usage
    assert "opencode" not in usage
    flags = shim.commands.read_text(encoding="utf-8")
    assert "--json-schema" in flags
    assert "--disable-slash-commands" in flags
    # The flash family carries its effort in the model name and rejects `--effort` next to
    # it ("--model gemini-3.8-flash-high conflicts with --effort=low"), so the shim must
    # rewrite the name instead of passing the flag.
    assert "--model gemini-3.8-flash-medium" in flags
    assert "--effort" not in flags


def test_a_model_without_an_effort_suffix_gets_the_flag(shim: Any) -> None:
    shim.agy.model = "claude-sonnet-4-6"
    shim.agy.effort = "low"
    shim.envelope(_envelope("ответ"))
    assert _ask(shim, _body()).status_code == 200
    flags = shim.commands.read_text(encoding="utf-8")
    assert "--model claude-sonnet-4-6 --effort low" in flags


def test_the_shim_effort_wins_over_the_serving_provider_one(shim: Any) -> None:
    """The answerer sends `reasoning_effort: none`; a teacher must not obey it by default."""
    shim.envelope(_envelope("ответ"))
    assert _ask(shim, _body()).status_code == 200
    assert "--model gemini-3.8-flash-medium" in shim.commands.read_text(encoding="utf-8")


def test_the_prompt_reaches_the_remote_byte_for_byte(shim: Any) -> None:
    """The base64 hop is the only place a 26k-char prompt can be mangled silently."""
    shim.envelope(_envelope("ответ"))
    body = _body()
    prompt = shim.prompt_from_messages(body["messages"])
    response = _ask(shim, body)
    assert response.status_code == 200
    command = shim.commands.read_text(encoding="utf-8")
    encoded = command.split("printf %s '", 1)[1].split("'", 1)[0]
    assert base64.b64decode(encoded).decode("utf-8") == prompt


def test_a_missing_envelope_names_the_reason(shim: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    (Path(shim.commands).parent / "envelope.json").write_text("", encoding="utf-8")
    monkeypatch.setenv("FAKE_SSH_STDERR", "jetski: no output produced")
    with pytest.raises(shim.AgyFailed) as caught:
        shim.agy.ask("вопрос", SCHEMA, "low")
    assert "no envelope" in str(caught.value)


def test_every_call_is_logged_with_its_tokens(shim: Any) -> None:
    shim.envelope(_envelope("ответ [69cf807731df1d62]"))
    assert _ask(shim, _body()).status_code == 200
    line = (shim.agy.log_path).read_text(encoding="utf-8").strip()
    record = json.loads(line)
    assert record["status"] == "SUCCESS"
    assert record["prompt_tokens"] == 11561
    assert record["effort"] == "medium"
    assert record["prompt_sha"]
