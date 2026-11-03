"""One directory per run, append-only, nothing is ever overwritten.

A fixed `sft_pilot.jsonl` truncated on start already erased one paid-for pilot. Every
artifact now goes to `runs/<utc>-<name>/` and only ever grows:

    meta.json     - arguments, spec (secrets stripped), git sha, model, prices, namespace
    records.jsonl - one line per training/eval record, flushed and fsynced immediately
    windows.jsonl - the full retrieval window: text, score, rank before and after packing
    calls.jsonl   - every model call: tag, latency, usage, cache hit, prompt head/tail
    errors.jsonl  - exceptions with traceback; a failed chunk never kills the run
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("SFT_RUNS", "~/.cache/ocrrag/sft/runs")).expanduser()
REPO = Path(__file__).resolve().parents[1]
_tag: ContextVar[str] = ContextVar("stage_tag", default="")

PRICES_USD_PER_TOKEN = {"input": 0.15e-6, "output": 0.60e-6, "cache_read": 0.003e-6}
SECRET_KEYS = {"api_key", "authorization", "x-opencode-session"}


@contextmanager
def tag(name: str) -> Iterator[None]:
    """Name the stage a model call belongs to; the cache sink reads it at call time."""
    token = _tag.set(name)
    try:
        yield
    finally:
        _tag.reset(token)


def current_tag() -> str:
    return _tag.get()


def git_sha() -> str:
    try:
        sha = subprocess.run(
            ["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "-C", str(REPO), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout.strip()
        return f"{sha}{'-dirty' if dirty else ''}"
    except OSError:
        return "nogit"


DONE_VARIANTS = {"positive", "rejected-question"}


def _finished_chunks(directory: Path) -> set[str]:
    """Chunks that were decided: answered, or a question the guard threw away.

    A failed chunk is not done and is retried. A chunk whose question was rejected *is*
    done: the generator is deterministic enough that a resume would only reject it again.
    """
    path = directory / "records.jsonl"
    if not path.exists():
        return set()
    done: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue  # a line cut by a kill is not a record
        meta = record.get("meta") or {}
        if meta.get("variant") in DONE_VARIANTS and meta.get("chunk_id"):
            done.add(str(meta["chunk_id"]))
    return done


def sanitize(value: Any) -> Any:
    """Keep the spec reproducible without writing credentials to disk."""
    if isinstance(value, dict):
        return {
            k: "<redacted>" if k.lower() in SECRET_KEYS else sanitize(v) for k, v in value.items()
        }
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    return value


class Run:
    """One run directory. Created before the first paid call, finished after the last.

    `resume` points at an existing directory: the new lines are appended to it, `meta.json`
    is kept and the new arguments land in `meta.resume-<stamp>.json`. Nothing already paid
    for is rewritten, and `done` tells the builder which chunks it does not need again.
    """

    def __init__(
        self,
        name: str,
        spec: Any,
        args: dict[str, Any],
        model: str,
        ns: str,
        resume: Path | None = None,
    ) -> None:
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        self.dir = resume if resume is not None else ROOT / f"{stamp}-{name}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.started = time.time()
        self.done: set[str] = _finished_chunks(self.dir)
        self._files = {
            name: (self.dir / name).open("a", encoding="utf-8")
            for name in ("records.jsonl", "windows.jsonl", "calls.jsonl", "errors.jsonl")
        }
        self.write(
            "meta.json",
            {
                "started": stamp,
                "args": args,
                "model": model,
                "ns": ns,
                "git": git_sha(),
                "python": os.sys.version.split()[0],
                "prices_usd_per_token": PRICES_USD_PER_TOKEN,
                "spec": sanitize(spec.model_dump(mode="json", exclude_none=False)),
            },
        )

    def write(self, name: str, payload: Any) -> None:
        (self.dir / name).write_text(json.dumps(payload, ensure_ascii=False, indent=1))

    def append(self, which: str, payload: dict[str, Any]) -> None:
        # Every line carries its own time: the files are append-only and get re-read days
        # later, when "which run wrote this and when" must be answerable without the shell.
        payload.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        payload.setdefault("elapsed_s", round(time.time() - self.started, 1))
        sink = self._files[which]
        sink.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sink.flush()
        os.fsync(sink.fileno())  # a killed run must not lose the paid-for line

    def record(self, payload: dict[str, Any]) -> None:
        # The id is what the export, the repair pass and every de-duplication key on. It is
        # derived here, once, instead of in six places that build a record: a row without an
        # id is a row the export cannot name, and it used to crash on exactly that.
        meta = payload.get("meta") or {}
        payload.setdefault("id", f"{meta.get('chunk_id', '')}:{meta.get('variant', '')}")
        self.append("records.jsonl", payload)

    def window(self, payload: dict[str, Any]) -> None:
        self.append("windows.jsonl", payload)

    def call(self, payload: dict[str, Any]) -> None:
        self.append("calls.jsonl", payload)

    def error(self, where: str, exc: BaseException) -> None:
        self.append(
            "errors.jsonl",
            {
                "where": where,
                "type": type(exc).__name__,
                "message": str(exc),
                "traceback": traceback.format_exc(),
            },
        )

    def finish(self, summary: dict[str, Any]) -> None:
        for sink in self._files.values():
            sink.flush()
            sink.close()
        self.write("summary.json", summary | {"seconds": round(time.time() - self.started, 1)})


__all__ = ["PRICES_USD_PER_TOKEN", "Run", "current_tag", "git_sha", "sanitize", "tag"]
