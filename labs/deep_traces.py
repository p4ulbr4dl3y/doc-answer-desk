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
import contextvars
import glob
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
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
TRACE_ROWS = STATE / "deep-rows.jsonl"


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
    # The searcher spec is rendered from labs/searcher_spec.tmpl.yaml; the module-level
    # TEMPLATE is the older deep-trace config. The dataset gate compares the trace with
    # the template named by the caller, so record that one when it is supplied.
    template = Path(os.environ.get("DEEP_TRACE_TEMPLATE") or TEMPLATE)
    return {
        "spec_path": str(spec_path),
        "spec_sha256": _sha256_file(spec_path),
        "template_sha256": _sha256_file(template),
        "template_path": str(template),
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
    slots = asyncio.Semaphore(max(1, args.concurrency))
    sink = asyncio.Lock()

    async def one(number: int, row: dict[str, Any]) -> None:
        async with slots:
            started = time.monotonic()
            record: dict[str, Any] = {
                "id": row.get("id", ""),
                "query": row["query"],
                "split": row.get("split", ""),
                "variant": row.get("variant", ""),
                "category": row.get("category", ""),
                "fact_elsewhere": bool(row.get("fact_elsewhere")),
                "fact_in_window": bool(row.get("fact_in_window")),
                "bucket": str(row.get("bucket") or ""),
                "unanswerable": bool(row.get("unanswerable")),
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
                    order = [str(chunk) for chunk in row.get("hits") or ()]
                    wanted = set(order)
                    by_id = {hit.chunk.id: hit for hit in hits if hit.chunk.id in wanted}
                    # Keep the recorded order: a fact-in-window row puts its source first,
                    # and the deployed window is capped at two hits.
                    chosen = [by_id[chunk] for chunk in order if chunk in by_id]
                    # The ids are stable across re-ingests, but a changed chunker would not
                    # find them: fall back to the current window instead of calling deep blind.
                    shown = chosen or hits
                    if row.get("fact_in_window") is False and row.get("source_chunk_id"):
                        # A fact-elsewhere row must not accidentally start with its own
                        # source: the point of the row is that the fact was not in the
                        # plain window, so the searcher has to go and find it.
                        source = str(row["source_chunk_id"])
                        shown = [hit for hit in shown if hit.chunk.id != source]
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
                        # A retry must not leave the other slots idle; only this row backs off.
                        await asyncio.sleep(min(30.0, 3.0 * attempt))
            if error:
                record.update({"error": error})
            record["seconds"] = round(time.monotonic() - started, 1)
            async with sink:
                _append(summary, record)
                sys.stdout.write(json.dumps(record, ensure_ascii=False) + "\n")
                sys.stdout.flush()
            sys.stderr.write(
                f"[{number}/{len(pending)}] {record.get('seconds')}s {row['query'][:60]}\n"
            )

    try:
        if max(1, args.concurrency) == 1:
            for number, row in enumerate(pending, 1):
                await one(number, row)
        else:
            await asyncio.gather(*(one(number, row) for number, row in enumerate(pending, 1)))
    finally:
        await pipeline.aclose()
    provenance["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    provenance["rows_done"] = len(pending)
    _write_json(sidecar, provenance)
    return 0


async def fresh(args: argparse.Namespace) -> int:
    """The first turn from scratch: the agent sees the question and nothing else.

    Every saved trace starts *after* a refusal, so the prompt already carries the window and
    the "already found" ids - and the family v2 needs most is the opposite one: question only,
    where its first search can actually pay off. `hits=[]` with no prior attempt is exactly the
    prompt the plugin builds for that case, so the trace stays the plugin's own record instead
    of a reconstruction, same as `deep-only`.
    """
    spec_path = Path(args.spec).expanduser()
    spec = load_spec(spec_path)
    trace = Path(args.trace or spec.stages[-1].config["trace_path"]).expanduser()
    trace.parent.mkdir(parents=True, exist_ok=True)
    summary = Path(args.summary).expanduser()
    summary.parent.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in (Path(p).expanduser() for p in args.questions):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            split = str(row.get("split") or "")
            if split and args.splits and split not in args.splits:
                continue
            query = str(row.get("query") or row.get("question") or "").strip()
            if not query or _normal(query) in seen:
                continue
            seen.add(_normal(query))
            rows.append({**row, "query": query})
    if args.shuffle:
        import random

        random.Random(args.shuffle).shuffle(rows)

    done = _done_queries(trace, summary, args.done_from)
    if args.offset:
        rows = rows[args.offset :]
    if args.limit:
        rows = rows[: args.limit]
    pending = [row for row in rows if _normal(row["query"]) not in done]
    sys.stderr.write(
        f"fresh: {len(rows)} rows, {len(pending)} pending, concurrency={args.concurrency}, "
        f"trace={trace}\n"
    )

    pipeline = await Pipeline.build(spec, build_registry(smoke=False))
    provenance = _provenance(args, spec_path, spec)
    provenance.update(
        {
            "namespace": pipeline.namespace,
            "pipeline_hash": pipeline.pipeline_hash,
            "index_hash": pipeline.index_hash,
            "trace_path": str(trace),
            "summary_path": str(summary),
            "prior": "none",
            "initial_hits": 0,
            "exclude_row_document": bool(args.exclude_row_document),
        }
    )
    sidecar = Path(args.provenance or (summary.with_suffix(".provenance.json"))).expanduser()
    _write_json(sidecar, provenance)
    deep = pipeline._escalations.get("deep")
    if deep is None:
        raise RuntimeError("spec has no answerer id=deep")
    if args.trace:
        # `--trace` must move the sink, not only the "done" bookkeeping: the plugin keeps its
        # own path from the spec, and a smoke run would otherwise land in the real collection.
        deep._settings = deep._settings.model_copy(update={"trace_path": str(trace)})
    deep.with_trace_meta(provenance)
    # A corpus-empty question must not see its own document. The plugin has no exclude knob
    # (production does not need one), so the collector wraps its search functions and filters
    # the row's document out of every hit. A context var keeps concurrent rows isolated.
    excluded_document: contextvars.ContextVar[frozenset[str]] = contextvars.ContextVar(
        "fresh_excluded_document", default=frozenset()
    )
    if args.exclude_row_document:
        original_search = deep._search
        original_search_many = deep._search_many

        async def filtered_search(*args: Any, **kwargs: Any) -> list[Any]:
            if original_search is None:
                return []
            hits = await original_search(*args, **kwargs)
            banned = excluded_document.get()
            return [hit for hit in hits if hit.chunk.document_id not in banned]

        async def filtered_search_many(*args: Any, **kwargs: Any) -> list[Any]:
            if original_search_many is None:
                return []
            hits = await original_search_many(*args, **kwargs)
            banned = excluded_document.get()
            return [hit for hit in hits if hit.chunk.document_id not in banned]

        deep._search = filtered_search  # type: ignore[assignment]
        deep._search_many = filtered_search_many  # type: ignore[assignment]

    slots = asyncio.Semaphore(max(1, args.concurrency))
    sink = asyncio.Lock()
    counts = {"ok": 0, "error": 0, "refused": 0, "searched": 0}

    async def one(number: int, row: dict[str, Any]) -> None:
        async with slots:
            started = time.monotonic()
            record: dict[str, Any] = {
                "id": row.get("id", ""),
                "query": row["query"],
                "split": row.get("split", ""),
                "variant": "fresh",
                "category": row.get("category", "fresh"),
                "fact_elsewhere": bool(row.get("fact_elsewhere")),
                "answerer": "deep-fresh",
                "spec_sha256": provenance["spec_sha256"],
                "namespace": provenance["namespace"],
                "shard": provenance["shard"],
            }
            error = ""
            answer = None
            for attempt in range(1, args.retries + 1):
                try:
                    # No window and no prior attempt: this is the prompt a first turn has.
                    document_id = str(row.get("document_id") or "")
                    token = excluded_document.set(
                        frozenset({document_id}) if document_id else frozenset()
                    )
                    try:
                        answer = await deep.answer(
                            row["query"], (), AnswerOptions(auto_citations=False)
                        )
                    finally:
                        excluded_document.reset(token)
                    error = ""
                    break
                except Exception as exc:
                    error = f"{type(exc).__name__}: {exc}".strip()[:400]
                    record["attempts"] = attempt
                    if attempt < args.retries:
                        await asyncio.sleep(min(30.0, 3.0 * attempt))
            if answer is not None:
                attrs = dict(answer.attrs or {})
                record.update(
                    {
                        "refused": answer.refused,
                        "citations": len(answer.citations),
                        "attrs": attrs,
                        "hits": int(attrs.get("hits") or 0),
                        "searches": int(attrs.get("searches") or 0),
                        "seconds": round(time.monotonic() - started, 1),
                    }
                )
            else:
                record["error"] = error
                record["seconds"] = round(time.monotonic() - started, 1)
            async with sink:
                _append(summary, record)
                counts["ok" if not error else "error"] += 1
                counts["refused"] += int(bool(record.get("refused")))
                counts["searched"] += int(bool(record.get("searches")))
            sys.stderr.write(
                f"[{number}/{len(pending)}] {record['seconds']}s refused={record.get('refused')} "
                f"cites={record.get('citations', 0)} {row['query'][:50]}\n"
            )

    try:
        await asyncio.gather(*(one(number, row) for number, row in enumerate(pending, 1)))
    finally:
        await pipeline.aclose()
    provenance["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    provenance["rows_done"] = len(pending)
    provenance["counts"] = dict(counts)
    _write_json(sidecar, provenance)
    sys.stdout.write(json.dumps({"counts": counts, "trace": str(trace)}, ensure_ascii=False) + "\n")
    return 0


class ScriptedClient:
    """Plays back the teacher's decisions against the live stand.

    The deep pass in production never starts from a bare question: it arrives with the prior
    refusal and the ids the first answerer already checked, and the plugin renders those into
    the system prompt. A collected `fresh` trace has neither, so training on it as-is would
    teach a context the model never sees. Replaying the recorded decisions through the real
    plugin, with the real prior, turns them into rows in the deployed shape - and the tool
    results come from the stand, so the window is the one production would show today.
    """

    def __init__(self, script: list[Any]) -> None:
        self._script = list(script)
        self._index = 0

    async def complete(self, messages: Any, **kwargs: Any) -> Any:
        from ocrrag_lib_llm import Reply

        if self._index < len(self._script):
            reply = self._script[self._index]
            self._index += 1
            return reply
        # The loop may ask once more for a final answer after the script is spent; repeating
        # the last text is what a model that already decided would do.
        last = self._script[-1] if self._script else None
        return last if last is not None else Reply(content="")

    async def aclose(self) -> None:
        return None


def script_of(record: dict[str, Any]) -> list[Any]:
    from ocrrag_lib_llm import Reply, ToolCall

    script: list[Any] = []
    for search in record.get("searches") or []:
        queries = [str(q) for q in (search.get("queries") or []) if str(q).strip()]
        if not queries:
            continue
        script.append(
            Reply(
                content="",
                tool_calls=(
                    ToolCall(
                        id=str(search.get("call_id") or f"call-{len(script)}"),
                        name="search_documents",
                        arguments=json.dumps({"queries": queries}, ensure_ascii=False),
                    ),
                ),
                finish_reason="tool_calls",
            )
        )
    final = str((record.get("final") or {}).get("content") or "").strip()
    script.append(Reply(content=final, finish_reason="stop"))
    return script


async def replay(args: argparse.Namespace) -> int:
    """Re-cut collected fresh traces into the escalation shape and write new traces.

    One question at a time per slot: the stand is the bottleneck, and a replay does exactly
    the searches the trace already paid for. The teacher is not called at all.
    """
    spec_path = Path(args.spec).expanduser()
    spec = load_spec(spec_path)
    trace = Path(args.trace).expanduser()
    trace.parent.mkdir(parents=True, exist_ok=True)
    summary = Path(args.summary).expanduser()
    summary.parent.mkdir(parents=True, exist_ok=True)

    records: list[dict[str, Any]] = []
    for pattern in args.traces:
        for name in sorted(glob.glob(str(Path(pattern).expanduser()))):
            for record in _read_jsonl(Path(name)):
                messages = record.get("messages") or []
                if len(messages) < 2 or messages[0].get("role") != "system":
                    continue
                if messages[1].get("role") != "user":
                    continue
                if any(m.get("role") == "assistant" for m in messages[:2]):
                    continue
                records.append(record)
    if args.limit:
        records = records[: args.limit]

    index = {}
    for row in _read_jsonl(TRACE_ROWS):
        index[_normal(str(row.get("query") or ""))] = row
    # The plain pass's window, by chunk id. The escalation hands the deeper answerer the
    # fragments the first one saw, so a replay must show the same text - not a fresh search
    # that returns a different top-40 and leaves the recovery block without ids.
    id2doc = _chunk_documents(STATE.parent / "corpus" / "deep-pg" / "eval_chunks.csv.gz")

    done = _done_queries(trace, summary)
    pending = [r for r in records if _normal(str(r.get("query") or "")) not in done]
    sys.stderr.write(f"replay: {len(records)} traces, {len(pending)} pending, trace={trace}\n")

    pipeline = await Pipeline.build(spec, build_registry(smoke=False))
    provenance = _provenance(args, spec_path, spec)
    provenance.update(
        {
            "namespace": pipeline.namespace,
            "pipeline_hash": pipeline.pipeline_hash,
            "index_hash": pipeline.index_hash,
            "trace_path": str(trace),
            "summary_path": str(summary),
            "prior": "from-rows",
        }
    )
    _write_json(Path(args.provenance).expanduser(), provenance)
    deep = pipeline._escalations.get("deep")
    if deep is None:
        raise RuntimeError("spec has no answerer id=deep")
    deep._settings = deep._settings.model_copy(update={"trace_path": str(trace)})
    deep.with_trace_meta(provenance)

    documents: dict[str, dict[str, Any]] = {}

    async def chunks_of(document_id: str) -> dict[str, Any]:
        if document_id not in documents:
            got = await pipeline.document_chunks(document_id)
            documents[document_id] = {chunk.id: chunk for chunk in got.chunks}
        return documents[document_id]

    async def prior_hits(row: dict[str, Any]) -> list[Any]:
        from ocrrag_core import Hit

        out = []
        for chunk_id in [str(c) for c in (row.get("hits") or ())]:
            document_id = id2doc.get(chunk_id)
            if not document_id:
                continue
            chunk = (await chunks_of(document_id)).get(chunk_id)
            if chunk is not None:
                out.append(Hit(chunk=chunk, score=0.0, score_kind="other", source="prior"))
        return out

    slots = asyncio.Semaphore(max(1, args.concurrency))
    sink = asyncio.Lock()
    counts = {"ok": 0, "error": 0, "refused": 0, "skipped": 0}

    async def one(number: int, record: dict[str, Any]) -> None:
        async with slots:
            query = str(record.get("query") or "")
            row = index.get(_normal(query))
            if row is None:
                counts["skipped"] += 1
                return
            started = time.monotonic()
            out: dict[str, Any] = {
                "id": row.get("id", ""),
                "query": query,
                "split": row.get("split", ""),
                "variant": "replay",
                "category": row.get("category", ""),
                "fact_elsewhere": bool(row.get("fact_elsewhere")),
                "answerer": "deep-replay",
                "spec_sha256": provenance["spec_sha256"],
                "namespace": provenance["namespace"],
                "shard": provenance["shard"],
            }
            error = ""
            try:
                chosen = await prior_hits(row)
                if not chosen:
                    raise RuntimeError("нет фрагментов первого прохода в индексе")
                prior = PriorAttempt(
                    refusal_text=str(row.get("refusal_text") or ""),
                    chunk_ids=tuple(dict.fromkeys(hit.chunk.id for hit in chosen)),
                )
                deep._client = ScriptedClient(script_of(record))
                answer = await deep.answer(
                    query,
                    chosen,
                    AnswerOptions(
                        prior=prior,
                        history=(Turn(role="assistant", text=prior.refusal_text),),
                        auto_citations=False,
                    ),
                )
                out.update(
                    {
                        "refused": answer.refused,
                        "citations": len(answer.citations),
                        "attrs": dict(answer.attrs or {}),
                        "hits": len(chosen),
                    }
                )
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}".strip()[:400]
                out["error"] = error
            out["seconds"] = round(time.monotonic() - started, 1)
            async with sink:
                _append(summary, out)
                counts["ok" if not error else "error"] += 1
                counts["refused"] += int(bool(out.get("refused")))
            sys.stderr.write(
                f"[{number}/{len(pending)}] {out['seconds']}s prior={out.get('hits', 0)} "
                f"refused={out.get('refused')} {query[:50]}\n"
            )

    try:
        await asyncio.gather(*(one(number, record) for number, record in enumerate(pending, 1)))
    finally:
        await pipeline.aclose()
    provenance["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    provenance["rows_done"] = len(pending)
    provenance["counts"] = dict(counts)
    _write_json(Path(args.provenance).expanduser(), provenance)
    sys.stdout.write(json.dumps({"counts": counts, "trace": str(trace)}, ensure_ascii=False) + "\n")
    return 0


def _chunk_documents(path: Path) -> dict[str, str]:
    """chunk id -> document id, from the index snapshot the stand was loaded with."""
    import csv
    import gzip

    if not path.exists():
        return {}
    out: dict[str, str] = {}
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for record in csv.reader(handle):
            if len(record) >= 3:
                out[record[1]] = record[2]
    return out


def _read_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            yield json.loads(line)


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

    first = commands.add_parser(
        "fresh",
        help="first turn from scratch: question only, no prior attempt, no shown ids",
    )
    first.add_argument("--spec", default=str(STATE / "spec.yaml"))
    first.add_argument("--trace", default="", help="default: the trace_path rendered into the spec")
    first.add_argument("--summary", default=str(STATE / "deep-fresh-summary.jsonl"))
    first.add_argument("--questions", action="append", required=True)
    first.add_argument(
        "--splits",
        default="train,dev,val",
        help="comma list of splits to accept; empty means all (do not include heldout/test)",
    )
    first.add_argument("--limit", type=int, default=0)
    first.add_argument("--offset", type=int, default=0, help="skip N rows (sharding)")
    first.add_argument("--shard", type=int, default=0, help="the shard number, for the provenance")
    first.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="questions in flight; the stand serialises searches, the teacher does not",
    )
    first.add_argument(
        "--retries",
        type=int,
        default=3,
        help="attempts per row; a dead upstream must not cost the question",
    )
    first.add_argument("--provenance", default="")
    first.add_argument(
        "--exclude-row-document",
        action="store_true",
        help="remove the row's own document from every hit (corpus-empty world)",
    )
    first.add_argument("--shuffle", type=int, default=0, help="seed; 0 keeps file order")
    first.add_argument(
        "--done-from",
        action="append",
        default=[],
        help="glob of the other shards' files; a question done there is not done again",
    )
    first.set_defaults(func=fresh, is_async=True)

    again = commands.add_parser(
        "replay",
        help="re-cut bare-question traces into the escalation shape, teacher not called",
    )
    again.add_argument("--spec", default=str(STATE / "spec.yaml"))
    again.add_argument("--traces", action="append", required=True)
    again.add_argument("--trace", default=str(STATE / "deep-replay.jsonl"))
    again.add_argument("--summary", default=str(STATE / "deep-replay-summary.jsonl"))
    again.add_argument("--provenance", default=str(STATE / "deep-replay.provenance.json"))
    again.add_argument("--limit", type=int, default=0)
    again.add_argument("--concurrency", type=int, default=4)
    again.set_defaults(func=replay, is_async=True)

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
    direct.add_argument(
        "--concurrency",
        type=int,
        default=1,
        help="questions in flight; the stand serialises searches, the teacher does not",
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
