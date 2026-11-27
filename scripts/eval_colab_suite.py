"""Run the eval suite in one Colab session: warm the VM once, then measure job after job.

`scripts/eval_colab.py` runs one spec and stops the VM. A suite of seven jobs that way pays
for llama.cpp, `uv sync`, server warm-up and the 162 MiB reranker upload seven times, and a
T4 quota is the scarce resource. This script bundles the repo, corpus, datasets and a
`jobs.json` once, launches the remote runner in suite mode, and polls `status.json` after
every job so progress is visible while it runs instead of only at the end.

    uv run python scripts/eval_colab_suite.py --dry-run
    uv run python scripts/eval_colab_suite.py --reuse --keep-session
    uv run python scripts/eval_colab_suite.py --write-baseline

Artifacts land in `.eval/colab/suite/`: `results/<job>/` with the snapshot, per-question
scores, predictions and (for answer jobs) the transcript, plus `status.json`, `run.log` and
`progress.json`. Retrieval baselines are compared with `data/golden/baselines/<job>.json`
when one exists; `--write-baseline` (re)writes them after an intended change.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from typing import Any

import yaml

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

import eval_colab as base  # noqa: E402
from ocrrag_eval.snapshot import ConfigError, Snapshot, compare  # noqa: E402

BASELINES = ROOT / "data/golden/baselines"
DEFAULT_SUITE = "configs/experiments/quality-suite.yaml"
DEFAULT_OUT = ".eval/colab/suite"
POLL_S = 30.0


def _say(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def _load_suite(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not payload.get("jobs"):
        raise SystemExit(f"{path}: no jobs")
    for job in payload["jobs"]:
        for key in ("name", "spec", "dataset"):
            if not job.get(key):
                raise SystemExit(f"{path}: job {job!r} has no {key}")
        if not (ROOT / job["spec"]).is_file():
            raise SystemExit(f"{path}: spec not found: {job['spec']}")
        if not (ROOT / job["dataset"]).is_file():
            raise SystemExit(f"{path}: dataset not found: {job['dataset']}")
    return payload


def _select(
    payload: dict[str, Any], only: str, skip_optional: bool, staging: Path
) -> list[dict[str, Any]]:
    """`--only a,b` also means "run a first": a short Colab session must bank what it can.

    Names are resolved after slicing, so `--only f-dev60-agent-s03` reruns one banked slice
    while `--only f-dev60-agent` still means the whole job, slices included.
    """
    parents = [job for job in payload["jobs"] if not (skip_optional and job.get("optional"))]
    expanded = _expand_slices(parents, staging)
    wanted = [name.strip() for name in only.split(",") if name.strip()]
    if not wanted:
        return expanded
    by_name = {job["name"]: job for job in expanded}
    slices_of: dict[str, list[dict[str, Any]]] = {}
    for job in expanded:
        if job.get("slice_of"):
            slices_of.setdefault(str(job["slice_of"]), []).append(job)
    chosen: list[dict[str, Any]] = []
    missing: list[str] = []
    for name in dict.fromkeys(wanted):
        if name in slices_of:
            chosen.extend(slices_of[name])
        elif name in by_name:
            chosen.append(by_name[name])
        else:
            missing.append(name)
    if missing:
        raise SystemExit(f"unknown jobs: {missing}")
    return chosen


def _expand_slices(jobs: list[dict[str, Any]], staging: Path) -> list[dict[str, Any]]:
    """`slices: N` turns one answer job into N jobs over N contiguous dataset rows.

    A T4 session here lives 15-30 minutes and one agent question costs tens of seconds, so a
    60-question answer job cannot finish in one session. Each slice is an ordinary job with
    its own name, table and `results/` directory: a session that dies leaves the finished
    slices banked, and `--merge <name>` reassembles them into the whole-slice metrics.

    Rows go round-robin (`rows[i::count]`), not in contiguous blocks. Both answer datasets
    end with a long run of refusal rows, and a contiguous tail slice would be ten refusals:
    no row carries relevance, so the harness refuses to score it. Round-robin gives every
    slice a mix, and predictions are aligned to questions by id, so the union of the slices
    is the same dataset in a different order.
    """
    expanded: list[dict[str, Any]] = []
    for job in jobs:
        count = int(job.get("slices") or 1)
        if count <= 1:
            expanded.append(job)
            continue
        source = ROOT / job["dataset"]
        rows = [line for line in source.read_text(encoding="utf-8").splitlines() if line.strip()]
        if count > len(rows):
            raise SystemExit(f"{job['name']}: {count} slices for {len(rows)} rows")
        target = staging / "slices"
        target.mkdir(parents=True, exist_ok=True)
        for index in range(count):
            path = target / f"{job['name']}-s{index:02d}.jsonl"
            path.write_text("\n".join(rows[index::count]) + "\n", encoding="utf-8")
            expanded.append(
                {
                    **job,
                    "name": f"{job['name']}-s{index:02d}",
                    "dataset": str(path),
                    "slice_of": job["name"],
                }
            )
        _say(f"{job['name']}: {len(rows)} rows in {index + 1} slices ({job['dataset']})")
    return expanded


def _merge(name: str, job: dict[str, Any], out: Path) -> int:
    """Reassembles `results/<name>-s*` into `results/<name>`, then rescores without a model.

    `ocrrag_eval score` applies the same metric definitions to the recorded predictions, and
    every metric is the mean of per-question rows, so the concatenation of the slices is the
    number a single 60-question run would have produced. Retrieval and answer metric rows are
    concatenated too: the paired bootstrap compares questions, not runs.
    """
    results = out / "results"
    expected = int(job.get("slices") or 1)
    slices = sorted(results.glob(f"{name}-s*"))
    if len(slices) != expected:
        missing = [
            f"{name}-s{index:02d}"
            for index in range(expected)
            if not (results / f"{name}-s{index:02d}" / "predictions.jsonl").is_file()
        ]
        raise SystemExit(f"{name}: {len(slices)}/{expected} slices banked; missing {missing}")

    target = results / name
    target.mkdir(parents=True, exist_ok=True)
    artifacts: dict[str, list[str]] = {}
    for artifact in ("predictions.jsonl", "scores.jsonl", "answer-scores.jsonl", "trace.jsonl"):
        parts = [directory / artifact for directory in slices if (directory / artifact).is_file()]
        if not parts:
            continue
        if len(parts) != len(slices):
            raise SystemExit(f"{name}: {artifact} present in {len(parts)}/{len(slices)} slices")
        (target / artifact).write_text(
            "".join(part.read_text(encoding="utf-8") for part in parts), encoding="utf-8"
        )
        artifacts[artifact] = [part.parent.name for part in parts]

    datasets = [directory / "dataset.jsonl" for directory in slices]
    if not all(path.is_file() for path in datasets):
        raise SystemExit(
            f"{name}: a slice has no resolved dataset.jsonl; slices recorded before this "
            "artifact cannot be merged into one score"
        )
    (target / "dataset.jsonl").write_text(
        "".join(path.read_text(encoding="utf-8") for path in datasets), encoding="utf-8"
    )

    first = json.loads((slices[0] / "snapshot.json").read_text(encoding="utf-8"))
    command = [
        sys.executable,
        "-m",
        "ocrrag_eval",
        "score",
        "--dataset",
        str(target / "dataset.jsonl"),
        "--predictions",
        str(target / "predictions.jsonl"),
        "--out",
        str(target / "snapshot.json"),
        "--namespace",
        str(first["namespace"]),
        "--k",
        str(first["k"]),
    ]
    if subprocess.run(command, capture_output=True, text=True).returncode != 0:
        raise SystemExit(f"{name}: score failed, see {target}")
    merged = json.loads((target / "snapshot.json").read_text(encoding="utf-8"))
    slice_metrics = {
        directory.name: json.loads((directory / "snapshot.json").read_text(encoding="utf-8")).get(
            "scores", []
        )
        for directory in slices
    }
    report = {
        "job": name,
        "dataset": job["dataset"],
        "questions": merged["questions"],
        "slices": artifacts,
        "metrics": merged["scores"],
        "answer_metrics": merged.get("answer_scores", []),
        "per_slice": slice_metrics,
    }
    (target / "merge.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    _say(
        f"{name}: merged {len(slices)} slices, {merged['questions']} questions | "
        + ", ".join(f"{item['name']} {item['value']:.4f}" for item in merged["scores"])
        + (
            " | "
            + ", ".join(f"{item['name']} {item['value']:.4f}" for item in merged["answer_scores"])
            if merged.get("answer_scores")
            else ""
        )
    )
    return 0


def _retry(action: Any, description: str, attempts: int = 4) -> Any:
    """Colab's contents API drops connections mid-upload often enough that one failure is noise.

    The uploads are idempotent (same target path), so a whole-file retry is safe even for the
    chunked reranker upload: the parts are re-sent and rejoined from scratch.
    """
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except SystemExit:
            if attempt == attempts:
                raise
            _say(f"{description} failed (attempt {attempt}/{attempts}), retrying")
            time.sleep(15 * attempt)
    return None


def _upload(session: str, local: Path, remote: str) -> None:
    """Chunked and resumable: `base._upload` splits big files and skips parts already sent."""
    _retry(lambda: base._upload(session, local, remote), f"upload {local.name}")


def _upload_datasets(session: str, jobs: list[dict[str, Any]]) -> dict[str, str]:
    """One upload per distinct dataset, named after the file, so a snapshot names its data.

    The remote path becomes the dataset label in `snapshot.json`: `dataset-0` says nothing
    six months later, `distill-subset30-v1:dev` does.
    """
    names: dict[str, str] = {}
    for job in jobs:
        source = (ROOT / job["dataset"]).resolve()
        if str(source) in names:
            continue
        remote = f"{source.stem}.jsonl"
        if remote in names.values():
            remote = f"{source.stem}-{len(names)}.jsonl"
        names[str(source)] = remote
        _upload(session, source, f"{base.REMOTE_DIR}/{remote}")
    return names


def _sync_artifacts(session: str, out: Path, cache: Path) -> None:
    """Pull what the VM has published so far; a corrupt archive is retried on the next poll."""
    archive = out / "results.tar.gz"
    if base._download(session, f"{base.REMOTE_DIR}/results.tar.gz", archive):
        try:
            with tarfile.open(archive, "r:gz") as bundle:
                bundle.extractall(out, filter="data")
        except (tarfile.TarError, EOFError):
            pass
    base._download(session, f"{base.REMOTE_DIR}/{cache.name}", cache)


def _wait_suite(
    session: str, out: Path, timeout_min: float, total: int, cache: Path
) -> dict[str, Any]:
    """Polls the VM filesystem; prints each job the moment its entry gets a verdict."""
    deadline = time.monotonic() + timeout_min * 60
    log_seen = 0
    printed = 0
    status: dict[str, Any] = {}
    unreachable = 0
    while True:
        if base._download(session, f"{base.REMOTE_DIR}/run.log", out / "run.log"):
            lines = (out / "run.log").read_text(errors="replace").splitlines()
            for line in lines[log_seen:]:
                print(f"    | {line}", flush=True)
            log_seen = len(lines)
        reachable = base._download(session, f"{base.REMOTE_DIR}/status.json", out / "status.json")
        if reachable:
            unreachable = 0
            status = json.loads((out / "status.json").read_text(encoding="utf-8"))
            entries = status.get("jobs") or []
            for entry in entries[printed:]:
                if entry.get("seconds") is None:
                    break
                printed += 1
                mark = "ok" if entry.get("ok") else "FAILED"
                metrics = entry.get("metrics") or {}
                answer = entry.get("answer_metrics") or {}
                detail = ", ".join(f"{name} {value:.4f}" for name, value in metrics.items())
                if answer:
                    detail += ("; " if detail else "") + ", ".join(
                        f"{name} {value:.4f}" for name, value in answer.items()
                    )
                _say(
                    f"job {entry['name']}: {mark} in {entry['seconds']:.0f}s "
                    f"({printed}/{total}) {detail}".rstrip()
                )
                _sync_artifacts(session, out, cache)
            (out / "progress.json").write_text(
                json.dumps(status, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
            )
        if base._download(session, f"{base.REMOTE_DIR}/run.exit", out / "run.exit"):
            time.sleep(3)
            if base._download(session, f"{base.REMOTE_DIR}/status.json", out / "status.json"):
                status = json.loads((out / "status.json").read_text(encoding="utf-8"))
            return status
        if not reachable:
            # A lost session answers 404 forever; six empty polls is a dead VM, not a slow job.
            unreachable += 1
            if unreachable >= 6:
                raise SystemExit(
                    f"session {session!r} stopped answering: the VM is gone. "
                    f"Finished jobs are in {out}/results; rerun the rest with --only"
                )
        if time.monotonic() > deadline:
            raise SystemExit(
                f"timed out after {timeout_min} min; the session is left running for inspection"
            )
        time.sleep(POLL_S)


def _unpack_results(out: Path) -> Path:
    """Extract over the banked results, never instead of them.

    Each session starts on a fresh VM, so its archive holds only the jobs that session ran.
    Wiping `results/` first would delete the jobs earlier sessions banked - and the merged
    directories built from them.
    """
    target = out / "results"
    archive = out / "results.tar.gz"
    if not archive.is_file():
        return target
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as bundle:
        bundle.extractall(out, filter="data")
    return target


def _dataset_label(job: dict[str, Any]) -> str:
    """`distill-subset30-v1:dev`, as `select_split` would have named it in a local run."""
    name = Path(job["dataset"]).stem
    return f"{name}:{job['split']}" if job.get("split") else name


def _gate(results: Path, jobs: list[dict[str, Any]], write: bool) -> tuple[list[str], list[str]]:
    """Compares retrieval snapshots with committed baselines; returns (problems, lines)."""
    problems: list[str] = []
    lines: list[str] = []
    for job in jobs:
        if job.get("answers") or job.get("slices") or job.get("slice_of"):
            continue
        snapshot = results / job["name"] / "snapshot.json"
        if not snapshot.is_file():
            problems.append(f"{job['name']}: no snapshot")
            continue
        current = Snapshot.model_validate_json(snapshot.read_text(encoding="utf-8"))
        baseline_path = BASELINES / f"{job['name']}.json"
        if write:
            # The VM knows the dataset as `dataset-0`; a committed baseline must name the file
            # it scores. The label is informational - comparability is `queries_sha` and the
            # metric values, both untouched here.
            payload = json.loads(snapshot.read_text(encoding="utf-8"))
            payload["dataset"] = _dataset_label(job)
            baseline_path.parent.mkdir(parents=True, exist_ok=True)
            baseline_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
            )
            lines.append(f"{job['name']}: baseline written to {baseline_path.relative_to(ROOT)}")
            continue
        if not baseline_path.is_file():
            lines.append(f"{job['name']}: no baseline yet ({baseline_path.name})")
            continue
        baseline = Snapshot.model_validate_json(baseline_path.read_text(encoding="utf-8"))
        try:
            regressions = compare(baseline, current)
        except ConfigError as exc:
            lines.append(f"{job['name']}: baseline not comparable - {exc}")
            continue
        if regressions:
            for item in regressions:
                problems.append(
                    f"{job['name']}: {item.metric} {item.baseline:.4f} -> {item.current:.4f} "
                    f"(-{item.drop:.4f})"
                )
        else:
            lines.append(f"{job['name']}: within tolerance of the baseline")
    return problems, lines


def _hardness(scores: Path) -> dict[str, Any]:
    """Share of answerable rows whose gold is not in the dense top-10 / top-40."""
    if not scores.is_file():
        return {}
    rows = [json.loads(line) for line in scores.read_text(encoding="utf-8").splitlines() if line]
    answerable = [row for row in rows if "recall@10" in row.get("values", {})]
    if not answerable:
        return {}
    outside_ten = sum(1 for row in answerable if row["values"]["recall@10"] == 0)
    outside_forty = sum(1 for row in answerable if row["values"].get("recall@40", 1) == 0)
    return {
        "questions": len(answerable),
        "outside_top10": round(outside_ten / len(answerable), 4),
        "outside_top40": round(outside_forty / len(answerable), 4),
    }


def _summary(results: Path, jobs: list[dict[str, Any]]) -> None:
    for job in jobs:
        snapshot = results / job["name"] / "snapshot.json"
        if not snapshot.is_file():
            _say(f"{job['name']}: no snapshot")
            continue
        payload = json.loads(snapshot.read_text(encoding="utf-8"))
        scores = ", ".join(
            f"{item['name']} {item['value']:.4f}" for item in payload.get("scores", [])
        )
        answers = ", ".join(
            f"{item['name']} {item['value']:.4f}" for item in payload.get("answer_scores", [])
        )
        _say(f"{job['name']}: {scores}" + (f" | {answers}" if answers else ""))
        hard = _hardness(results / job["name"] / "scores.jsonl")
        if hard:
            _say(
                f"{job['name']}: gold outside top-10 {hard['outside_top10']:.1%}, "
                f"outside top-40 {hard['outside_top40']:.1%} of {hard['questions']}"
            )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--suite", default=DEFAULT_SUITE)
    parser.add_argument("--only", default="", help="comma-separated job names")
    parser.add_argument("--skip-optional", action="store_true", help="drop jobs marked optional")
    parser.add_argument("--corpus", default="", help="override the suite's corpus")
    parser.add_argument("--tokenizer", default="", help="override the suite's tokenizer")
    parser.add_argument("--embed-cache", default="", help="override the suite's embed cache")
    parser.add_argument("--session", default="eval")
    parser.add_argument("--gpu", default="T4")
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--reuse", action="store_true", help="reuse an existing session")
    parser.add_argument("--keep-session", action="store_true", help="do not stop the VM")
    parser.add_argument("--timeout-min", type=float, default=180.0)
    parser.add_argument("--answerer-key", default="", help="defaults to the local auth file")
    parser.add_argument("--write-baseline", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--merge",
        default="",
        help="merge banked `name-s*` slices into `name` and rescore; needs no session",
    )
    args = parser.parse_args(argv)

    suite = _load_suite(ROOT / args.suite)
    out = Path(args.out).resolve()
    if args.merge:
        names = [item.strip() for item in args.merge.split(",") if item.strip()]
        by_name = {job["name"]: job for job in suite["jobs"]}
        missing = [name for name in names if name not in by_name]
        if missing:
            raise SystemExit(f"unknown jobs: {missing}")
        for name in names:
            _merge(name, by_name[name], out)
        return 0

    (out / "staging").mkdir(parents=True, exist_ok=True)
    jobs = _select(suite, args.only, args.skip_optional, out / "staging")
    corpus = Path(args.corpus or suite["corpus"]).expanduser()
    tokenizer = Path(args.tokenizer or suite["tokenizer"]).expanduser()
    embed_cache = Path(args.embed_cache or suite["embed_cache"]).expanduser()
    rerank = Path(suite["rerank_model"]).expanduser()
    answerer = suite.get("answerer") or {}
    needs_answerer = any(job.get("answers") for job in jobs)

    if not corpus.is_dir():
        raise SystemExit(f"corpus not found: {corpus}")
    if not tokenizer.is_file():
        raise SystemExit(f"tokenizer not found: {tokenizer}")
    if not rerank.is_file():
        raise SystemExit(f"reranker GGUF not found: {rerank}")
    key = base._answerer_key(args.answerer_key) if needs_answerer else ""

    _say(f"{len(jobs)} jobs: {', '.join(job['name'] for job in jobs)}")
    for job in jobs:
        _say(f"  {job['name']:20s} {job['spec']}  {job['dataset']}  split={job.get('split', '')}")
    if args.dry_run:
        _say(f"session {args.session!r} on {args.gpu}; artifacts -> {out}")
        return 0

    base._preflight(
        argparse.Namespace(
            corpus=str(corpus),
            spec=jobs[0]["spec"],
            tokenizer=str(tokenizer),
            dataset="",
            questions=0,
            rerank_model=str(rerank),
        )
    )
    out.mkdir(parents=True, exist_ok=True)
    staging = out / "staging"
    staging.mkdir(exist_ok=True)
    base._bundle_repo(staging / "repo.tar.gz")
    base._bundle_dir(corpus.resolve(), staging / "corpus.tar.gz", "corpus")

    exists = base._session_exists(args.session)
    if exists and not args.reuse:
        raise SystemExit(f"session {args.session!r} already exists: pass --reuse, or stop it first")
    if not exists:
        _say(f"creating session {args.session!r} on {args.gpu}")
        base._colab("new", "-s", args.session, "--gpu", args.gpu, timeout=None)

    base._exec(
        args.session,
        "import pathlib\n"
        f"root = pathlib.Path({base.REMOTE_DIR!r})\n"
        "root.mkdir(parents=True, exist_ok=True)\n"
        "for name in ('status.json', 'run.exit', 'run.log', 'results.tar.gz'):\n"
        "    (root / name).unlink(missing_ok=True)\n"
        "print('__CLEANED__')\n",
    )
    for name in ("repo.tar.gz", "corpus.tar.gz"):
        _upload(args.session, staging / name, f"{base.REMOTE_DIR}/{name}")
    _upload(
        args.session,
        SCRIPTS / "colab_eval_remote.py",
        f"{base.REMOTE_DIR}/colab_eval_remote.py",
    )
    remote_datasets = _upload_datasets(args.session, jobs)
    payload = {
        "jobs": [
            {
                **{
                    key_name: job.get(key_name)
                    for key_name in ("name", "split", "answers", "trace", "k", "limit")
                    if job.get(key_name)
                },
                "spec": job["spec"],
                "dataset": remote_datasets[str((ROOT / job["dataset"]).resolve())],
            }
            for job in jobs
        ]
    }
    jobs_path = staging / "jobs.json"
    jobs_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    _upload(args.session, jobs_path, f"{base.REMOTE_DIR}/jobs.json")
    _upload(args.session, tokenizer, f"{base.REMOTE_DIR}/{tokenizer.name}")
    if embed_cache.is_file():
        _upload(args.session, embed_cache, f"{base.REMOTE_DIR}/{embed_cache.name}")
    if not base._remote_has(args.session, rerank.name):
        _say(f"uploading reranker GGUF {rerank.name} ({rerank.stat().st_size // 1048576} MiB)")
        _retry(
            lambda: base._upload(args.session, rerank, f"{base.REMOTE_DIR}/{rerank.name}"),
            f"upload {rerank.name}",
            attempts=3,
        )

    remote_args = [
        "--workdir",
        base.REMOTE_DIR,
        "--jobs",
        "jobs.json",
        "--port",
        "8098",
        "--rerank-port",
        "8090",
        "--rerank-model",
        rerank.name,
        "--tokenizer",
        tokenizer.name,
        "--embed-cache",
        embed_cache.name,
        "--spans-per-document",
        "5",
        "--answerer-url",
        base.DEFAULT_ANSWERER_URL,
        "--answerer-model",
        str(answerer.get("model") or base.DEFAULT_ANSWERER_MODEL),
        "--answerer-key",
        key,
        "--answerer-session",
        base.DEFAULT_ANSWERER_SESSION,
        "--answerer-extra-body",
        str(answerer.get("extra_body") or base.DEFAULT_ANSWERER_EXTRA_BODY),
    ]
    for stale in ("status.json", "run.exit", "progress.json"):
        (out / stale).unlink(missing_ok=True)
    base._launch(args.session, remote_args)
    _say(f"suite started, polling every {POLL_S:.0f}s")
    status = _wait_suite(args.session, out, args.timeout_min, len(jobs), embed_cache) or {}

    for remote, local in (("results.tar.gz", out / "results.tar.gz"), ("run.log", out / "run.log")):
        base._download(args.session, f"{base.REMOTE_DIR}/{remote}", local)
    results = _unpack_results(out)
    # The VM's cache holds every vector the suite computed: bring it back for the next run.
    base._download(args.session, f"{base.REMOTE_DIR}/{embed_cache.name}", embed_cache)

    _summary(results, jobs)
    problems, lines = _gate(results, jobs, args.write_baseline)
    for line in lines:
        _say(line)
    for problem in problems:
        _say(f"REGRESSION {problem}")

    left = results / "c-hard-v2-dense" / "scores.jsonl"
    right = results / "d-hard-v2-hybrid" / "scores.jsonl"
    if left.is_file() and right.is_file():
        _say("paired bootstrap: dense -> hybrid on hard-v2")
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "labs/paired_bootstrap.py"),
                "--left",
                str(left),
                "--right",
                str(right),
                "--label",
                "hard-v2: dense -> hybrid+rerank",
                "--json",
                str(out / "bootstrap-hard-v2.json"),
            ],
            check=False,
        )

    ok = bool(status.get("ok")) and not problems
    if not status.get("ok"):
        _say(f"suite did not finish: {status.get('error') or status.get('current') or 'unknown'}")
        _say("finished jobs are in progress.json; the session is left for inspection")
    elif not args.keep_session:
        _say(f"stopping session {args.session!r}")
        base._colab("stop", "-s", args.session, timeout=None)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
