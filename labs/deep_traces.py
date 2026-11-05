"""Collect deep-pass traces for agent-answerer SFT.

The pipeline is `plain -> agent`: the primary answers first, and only a refusal hands the
question to the deep agent. Every deep turn is appended to a JSONL trace by the plugin
(`trace_path` in the spec), so the output is exactly what the model saw, not a reconstruction.

The spec is rendered from `configs/experiments/replay-giga-deep-trace.yaml` with the provider
key and a trace path. The rendered file lives under `~/.cache/ocrrag` and is chmod 600: the key
must never enter the repository.

    # once: render the private spec
    .venv/bin/python labs/deep_traces.py render

    # collect, resuming from the summary/trace already on disk
    .venv/bin/python labs/deep_traces.py collect \\
        --questions ~/.cache/ocrrag/deep-trace/plain-questions.jsonl \\
        --questions data/golden/distill-subset30-v1.jsonl

The index is assumed to exist. `ocrrag_eval run` with a one-question dataset and no `--answers`
ingests the corpus without paying for answers:

    .venv/bin/python -m ocrrag_eval run --spec ~/.cache/ocrrag/deep-trace/spec.yaml \\
        --corpus ~/work/corpus/distill-ocr/pages --dataset ~/.cache/ocrrag/deep-trace/seed.jsonl \\
        --out ~/.cache/ocrrag/deep-trace/seed.json
"""

from __future__ import annotations

import argparse
import asyncio
import glob
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import anyio
import yaml
from ocrrag_core import AnswerOptions, Pipeline, PriorAttempt, Turn, load_spec
from ocrrag_eval.runner import build_registry
from ocrrag_services import LOCAL_PRINCIPAL, PipelineService

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TEMPLATE = ROOT / "configs" / "experiments" / "replay-giga-deep-trace.yaml"
STATE = Path("~/.cache/ocrrag/deep-trace").expanduser()


def _repo_key() -> str:
    """Fallback: the key already used by the agent config on this box."""
    path = ROOT / "configs" / "pipeline" / "agent.yaml"
    try:
        spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return ""
    for stage in (spec or {}).get("stages", ()):
        if stage.get("port") == "answerer":
            return str((stage.get("config") or {}).get("api_key") or "")
    return ""


def _repo_session() -> str:
    path = ROOT / "configs" / "pipeline" / "agent.yaml"
    try:
        spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return ""
    for stage in (spec or {}).get("stages", ()):
        headers = (stage.get("config") or {}).get("headers") or {}
        if headers.get("x-opencode-session"):
            return str(headers["x-opencode-session"])
    return ""


def render(args: argparse.Namespace) -> int:
    key = args.api_key or os.environ.get("OPENCODE_API_KEY") or _repo_key()
    if not key:
        sys.stderr.write("render: no API key (--api-key, OPENCODE_API_KEY or agent.yaml)\n")
        return 2
    session = args.session or os.environ.get("OPENCODE_SESSION") or _repo_session()
    if not session:
        session = f"ses_{uuid.uuid4().hex}"
    out = Path(args.out).expanduser()
    trace = Path(args.trace).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    trace.parent.mkdir(parents=True, exist_ok=True)
    text = TEMPLATE.read_text(encoding="utf-8")
    text = (
        text.replace("__PRIMARY_URL__", args.primary_url)
        .replace("__PRIMARY_MODEL__", args.primary_model)
        .replace("__DEEP_KEY__", key)
        .replace("__DEEP_SESSION__", session)
        .replace("__REASONING_EFFORT__", args.effort)
        .replace("__TRACE_PATH__", str(trace))
    )
    out.write_text(text, encoding="utf-8")
    out.chmod(0o600)
    sys.stderr.write(f"render: {out}\ntrace:  {trace}\n")
    return 0


def _normal(query: str) -> str:
    return " ".join(query.lower().split())


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    try:
        return _sha256_bytes(path.read_bytes())
    except OSError:
        return ""


def _code_state() -> dict[str, str]:
    """What code produced the trace: the revision and the uncommitted patch on top of it.

    The collection box runs with the plugin patch uncommitted, so the revision alone
    does not identify the code. The diff is hashed too: two collections with the same
    revision and different diffs are different collections.
    """
    state = {"git_rev": "", "git_dirty": "no", "git_diff_sha256": ""}
    try:
        rev = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        state["git_rev"] = rev.stdout.strip()
        diff = subprocess.run(
            ["git", "-C", str(ROOT), "diff", "HEAD"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        state["git_dirty"] = "yes" if diff.stdout.strip() else "no"
        state["git_diff_sha256"] = _sha256_bytes(diff.stdout.encode("utf-8"))
    except (OSError, subprocess.SubprocessError):
        pass
    return state


def _provenance(args: argparse.Namespace, spec_path: Path, spec: Any) -> dict[str, Any]:
    """Everything needed to reproduce one trace, and to place it in the collection.

    The trace is the only artifact the dataset is built from. If it does not say
    which spec, which code, which index and which shard produced it, the rows
    cannot be checked against each other later.
    """
    deep = spec.stages[-1]
    config = deep.config or {}
    headers = config.get("headers") or {}
    return {
        "spec_path": str(spec_path),
        "spec_sha256": _sha256_file(spec_path),
        "template_sha256": _sha256_file(TEMPLATE),
        "corpus": spec.corpus,
        "corpus_version": spec.corpus_version,
        "model": config.get("model", ""),
        "effort": (config.get("extra_body") or {}).get("reasoning_effort", ""),
        "session": headers.get("x-opencode-session", ""),
        "shard": getattr(args, "shard", 0),
        "offset": getattr(args, "offset", 0),
        "limit": getattr(args, "limit", 0),
        "rows": list(getattr(args, "rows", ()) or ()),
        "splits": getattr(args, "splits", ""),
        "host": platform.node(),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        **_code_state(),
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_questions(paths: list[Path], splits: set[str]) -> list[dict[str, Any]]:
    """Golden and synthetic files in one list; `query` (golden) and `question` (SFT) agree.

    `splits` is the training side of the data. Heldout/test questions must not become SFT
    targets: a trace collected on them turns the next eval into a memory test.
    """
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in paths:
        source = path.stem
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            row = json.loads(line)
            split = str(row.get("split") or (row.get("meta") or {}).get("split") or "")
            if split and splits and split not in splits:
                continue
            query = str(row.get("query") or row.get("question") or "").strip()
            if not query or _normal(query) in seen:
                continue
            seen.add(_normal(query))
            rows.append(
                {
                    "id": str(row.get("id") or f"{source}:{number}"),
                    "source": source,
                    "query": query,
                    "split": split,
                    "must_refuse": bool(row.get("must_refuse")),
                }
            )
    return rows


def _trace_queries(path: Path) -> set[str]:
    """The questions this file really holds.

    A row that ended in an error holds no trace: counting it would drop the question
    for good, and the collection never revisits it.
    """
    if not path.exists():
        return set()
    seen: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("error"):
            continue
        query = row.get("query") or ""
        if query:
            seen.add(_normal(str(query)))
    return seen


def _append(path: Path, row: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as sink:
        sink.write(json.dumps(row, ensure_ascii=False) + "\n")
        sink.flush()


def _done_queries(trace: Path, summary: Path, extra: list[str] | None = None) -> set[str]:
    """The questions that are really finished.

    A row that ended in an error is not finished: it produced no trace, so the
    dataset would silently lose it. Counting it as done would drop the question
    for good, and the collection never revisits it.

    `extra` are the files of the other shards. The shards cut the rows into
    disjoint slices, but a question finished by one shard must not be collected
    again by another one, or the dataset gets a duplicate of the same trace.
    """
    seen = _trace_queries(trace) | _trace_queries(summary)
    for pattern in extra or []:
        paths = (
            sorted(Path().glob(pattern))
            if not os.path.isabs(pattern)
            else sorted(Path(p) for p in glob.glob(pattern))
        )
        for path in paths:
            if path.resolve() in (trace.resolve(), summary.resolve()):
                continue
            seen |= _trace_queries(path)
    return seen


async def collect(args: argparse.Namespace) -> int:
    spec = Path(args.spec).expanduser()
    if not spec.exists():
        sys.stderr.write(f"collect: spec not found: {spec} (run render first)\n")
        return 2
    raw = yaml.safe_load(spec.read_text(encoding="utf-8"))
    trace = Path(args.trace or raw["stages"][-1]["config"]["trace_path"]).expanduser()
    trace.parent.mkdir(parents=True, exist_ok=True)
    summary = Path(args.summary).expanduser()
    summary.parent.mkdir(parents=True, exist_ok=True)
    questions = load_questions(
        [Path(p).expanduser() for p in args.questions],
        {s.strip() for s in args.splits.split(",") if s.strip()},
    )
    if args.shuffle:
        import random

        random.Random(args.shuffle).shuffle(questions)

    done = _done_queries(trace, summary)
    pending = [row for row in questions if _normal(row["query"]) not in done]
    if args.limit:
        pending = pending[: args.limit]
    sys.stderr.write(
        f"collect: {len(questions)} questions, {len(pending)} pending, "
        f"trace={trace}, summary={summary}\n"
    )

    service = await PipelineService.open(spec, registry=build_registry(smoke=False))
    try:
        for number, row in enumerate(pending, 1):
            started = time.monotonic()
            record: dict[str, Any] = {**row, "answerer": "primary"}
            try:
                answer = await service.ask(LOCAL_PRINCIPAL, row["query"], escalate=True)
                record.update(
                    {
                        "refused": answer.refused,
                        "escalation": (
                            answer.escalation.model_dump(mode="json")
                            if answer.escalation is not None
                            else None
                        ),
                        "answerer": ("deep" if answer.escalation is not None else "primary"),
                        "citations": len(answer.citations),
                        "attrs": dict(answer.attrs or {}),
                    }
                )
            except Exception as exc:  # a dead provider must cost one row, not the run
                record.update({"error": f"{type(exc).__name__}: {exc}".strip()[:400]})
            record["seconds"] = round(time.monotonic() - started, 1)
            _append(summary, record)
            sys.stdout.write(json.dumps(record, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            sys.stderr.write(
                f"[{number}/{len(pending)}] {record.get('answerer')} "
                f"{record.get('seconds')}s {row['query'][:60]}\n"
            )
    finally:
        await service.aclose()
    return 0


async def deep_only(args: argparse.Namespace) -> int:
    """Call the deep plugin directly on recorded refusals, without replaying the primary.

    The rows come from the plain SFT set: they already hold the refusal the primary gave and
    the chunk ids it was shown. Re-running the primary on this box costs 60-90 s per question
    for a decision we already know; the deep policy is what the trace is for.
    """
    spec_path = Path(args.spec).expanduser()
    spec = load_spec(spec_path)
    trace = Path(args.trace or spec.stages[-1].config["trace_path"]).expanduser()
    trace.parent.mkdir(parents=True, exist_ok=True)
    summary = Path(args.summary).expanduser()
    summary.parent.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in (Path(p).expanduser() for p in args.rows):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            split = str(row.get("split") or "")
            if split and args.splits and split not in args.splits:
                continue
            query = str(row.get("query") or "").strip()
            if not query or _normal(query) in seen:
                continue
            seen.add(_normal(query))
            rows.append({**row, "query": query})
    if args.shuffle:
        import random

        random.Random(args.shuffle).shuffle(rows)

    done = _done_queries(trace, summary, args.done_from)
    # The shard slice is cut from the whole list, not from the pending one: a shard that
    # restarts must own the same rows it owned before, or two shards collect the same
    # question twice and the dataset gets a duplicate.
    if args.offset:
        rows = rows[args.offset :]
    if args.limit:
        rows = rows[: args.limit]
    pending = [row for row in rows if _normal(row["query"]) not in done]
    sys.stderr.write(f"deep-only: {len(rows)} rows, {len(pending)} pending, trace={trace}\n")

    pipeline = await Pipeline.build(spec, build_registry(smoke=False))
    provenance = _provenance(args, spec_path, spec)
    provenance.update(
        {
            "namespace": pipeline.namespace,
            "pipeline_hash": pipeline.pipeline_hash,
            "index_hash": pipeline.index_hash,
            "trace_path": str(trace),
            "summary_path": str(summary),
        }
    )
    sidecar = Path(args.provenance or (summary.with_suffix(".provenance.json"))).expanduser()
    _write_json(sidecar, provenance)
    deep = pipeline._escalations.get("deep")
    if deep is None:
        raise RuntimeError("spec has no answerer id=deep")
    # The plugin writes the trace, so the plugin is where the provenance goes.
    deep.with_trace_meta(provenance)
    try:
        for number, row in enumerate(pending, 1):
            started = time.monotonic()
            record: dict[str, Any] = {
                "id": row.get("id", ""),
                "query": row["query"],
                "split": row.get("split", ""),
                "variant": row.get("variant", ""),
                "category": row.get("category", ""),
                "fact_elsewhere": bool(row.get("fact_elsewhere")),
                "answerer": "deep-direct",
                "spec_sha256": provenance["spec_sha256"],
                "namespace": provenance["namespace"],
                "shard": provenance["shard"],
            }
            # A transport hiccup on the reranker must cost a retry, not a question:
            # the row is a paid teacher call, and the dataset cannot invent it again.
            error = ""
            for attempt in range(1, args.retries + 1):
                try:
                    hits = await pipeline.retrieve(row["query"], k=spec.options.retrieve.k)
                    wanted = {str(chunk) for chunk in row.get("hits") or ()}
                    chosen = [hit for hit in hits if hit.chunk.id in wanted]
                    # The ids are stable across re-ingests, but a changed chunker would not
                    # find them: fall back to the current window instead of calling deep blind.
                    shown = chosen or hits
                    prior = PriorAttempt(
                        refusal_text=str(row.get("refusal_text") or ""),
                        chunk_ids=tuple(hit.chunk.id for hit in shown),
                    )
                    opts = AnswerOptions(
                        prior=prior,
                        history=(Turn(role="assistant", text=prior.refusal_text),),
                        auto_citations=False,
                    )
                    answer = await deep.answer(row["query"], shown, opts)
                    record.update(
                        {
                            "refused": answer.refused,
                            "citations": len(answer.citations),
                            "attrs": dict(answer.attrs or {}),
                            "hits": len(shown),
                        }
                    )
                    error = ""
                    break
                except Exception as exc:  # a dead upstream must cost one attempt, not the run
                    error = f"{type(exc).__name__}: {exc}".strip()[:400]
                    record["attempts"] = attempt
                    if attempt < args.retries:
                        # Blocked on purpose: the run is one question at a time and a fire-and-
                        # forget retry would put two searches on a dying reranker.
                        await asyncio.sleep(min(30.0, 3.0 * attempt))
            if error:
                record.update({"error": error})
            record["seconds"] = round(time.monotonic() - started, 1)
            _append(summary, record)
            sys.stdout.write(json.dumps(record, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            sys.stderr.write(
                f"[{number}/{len(pending)}] {record.get('seconds')}s {row['query'][:60]}\n"
            )
    finally:
        await pipeline.aclose()
    provenance["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    provenance["rows_done"] = len(pending)
    _write_json(sidecar, provenance)
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="deep_traces", description=__doc__.splitlines()[0])
    commands = root.add_subparsers(dest="command", required=True)

    make = commands.add_parser("render", help="write the private deep spec from the template")
    make.add_argument("--out", default=str(STATE / "spec.yaml"))
    make.add_argument("--trace", default=str(STATE / "traces.jsonl"))
    make.add_argument("--primary-url", default="http://127.0.0.1:8082")
    make.add_argument("--primary-model", default="LFM3-1.7B")
    make.add_argument("--api-key", default="")
    make.add_argument("--session", default="")
    make.add_argument(
        "--effort",
        default="low",
        choices=("low", "medium", "high"),
        help="teacher reasoning effort; higher costs seconds per trace",
    )
    make.set_defaults(func=render)

    run = commands.add_parser("collect", help="ask questions through plain -> deep")
    run.add_argument("--spec", default=str(STATE / "spec.yaml"))
    run.add_argument("--trace", default="", help="default: the trace_path rendered into the spec")
    run.add_argument("--summary", default=str(STATE / "summary.jsonl"))
    run.add_argument("--questions", action="append", required=True)
    run.add_argument(
        "--splits",
        default="train,dev,val",
        help="comma list of splits to accept; empty means all (do not include heldout/test)",
    )
    run.add_argument("--limit", type=int, default=0)
    run.add_argument("--shuffle", type=int, default=0, help="seed; 0 keeps file order")
    run.set_defaults(func=collect, is_async=True)

    direct = commands.add_parser(
        "deep-only", help="call the deep answerer on recorded refusals (no primary replay)"
    )
    direct.add_argument("--spec", default=str(STATE / "spec.yaml"))
    direct.add_argument(
        "--trace", default="", help="default: the trace_path rendered into the spec"
    )
    direct.add_argument("--summary", default=str(STATE / "deep-summary.jsonl"))
    direct.add_argument("--rows", action="append", required=True)
    direct.add_argument(
        "--splits",
        default="train,dev,val",
        help="comma list of splits to accept; empty means all (do not include heldout/test)",
    )
    direct.add_argument("--limit", type=int, default=0)
    direct.add_argument("--offset", type=int, default=0, help="skip N pending rows (sharding)")
    direct.add_argument("--shard", type=int, default=0, help="the shard number, for the provenance")
    direct.add_argument(
        "--provenance",
        default="",
        help="where to write the provenance sidecar; default: next to the summary",
    )
    direct.add_argument("--shuffle", type=int, default=0, help="seed; 0 keeps file order")
    direct.add_argument(
        "--done-from",
        action="append",
        default=[],
        help="glob of the other shards' files; a question done there is not done again",
    )
    direct.add_argument(
        "--retries",
        type=int,
        default=3,
        help="attempts per row; a dead upstream must not cost the question",
    )
    direct.set_defaults(func=deep_only, is_async=True)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if getattr(args, "is_async", False):
        return anyio.run(args.func, args)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
