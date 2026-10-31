"""One eval run inside a Colab VM: llama.cpp on the GPU, pgvector from `pgserver`, no docker.

Launched detached by `scripts/eval_colab.py`; not meant to be called by hand. Two stages:

    --stage bootstrap   system python, stdlib only: unpack the repo and corpus, `uv sync`,
                        fetch the llama.cpp CUDA build and the GGUFs, start `llama-server`
                        (embedder, plus the reranker when the spec has one), warm both up,
                        then re-run this file with the venv interpreter
    --stage eval        venv python: `pgserver` in-process, patch the spec with the live DSN
                        and the endpoints, run `ocrrag_eval`, write `status.json`

Every wait is bounded and every failure lands in `status.json`: the orchestrator reads that
file instead of keeping a shell open, because `colab exec` drops long cells.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

LLAMA_TAG = "b12015"
CUDA_VARIANT = "cuda-12.8-x64"
VULKAN_VARIANT = "vulkan-x64"
RELEASE = "https://github.com/ggml-org/llama.cpp/releases/download"
HEALTH_TIMEOUT_S = 420.0
WARMUP_TEXT = "прогрев ядра перед eval"
# Embedder and reranker share the binary but not the flags. `-np 1 -b/-ub 8192` is the stable
# set for b12015 on a T4: 2048-token ubatches with four slots dropped the connection.
SERVER_FLAGS: dict[str, str] = {
    "embed": "--embeddings --pooling mean",
    "rerank": "--rerank --pooling rank",
}
SERVER_PATHS: dict[str, str] = {"embed": "/v1/embeddings", "rerank": "/v1/rerank"}
REDACTED = "<redacted>"


def _say(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def _sh(
    command: str,
    *,
    cwd: Path | None = None,
    timeout: float = 1800.0,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Shell call whose stderr is folded into stdout: the orchestrator ships one log file."""
    _say(f"$ {command}")
    result = subprocess.run(
        command,
        shell=True,
        cwd=cwd,
        text=True,
        capture_output=True,
        timeout=timeout,
    )
    if result.stdout.strip():
        print(result.stdout.rstrip(), flush=True)
    if result.stderr.strip():
        print(result.stderr.rstrip(), flush=True)
    if check and result.returncode != 0:
        raise RuntimeError(f"exit {result.returncode}: {command}")
    return result


# --- artifact acquisition --------------------------------------------------


def _download(url: str, target: Path) -> Path:
    """curl when present (resume + progress), urllib otherwise. Called once per file."""
    if target.exists() and target.stat().st_size > 0:
        _say(f"cached {target.name} ({target.stat().st_size // 1048576} MiB)")
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("curl"):
        _sh(f"curl -fL --retry 3 -o {target} {url}", timeout=3600)
    else:
        with urllib.request.urlopen(url, timeout=120) as response, target.open("wb") as out:
            shutil.copyfileobj(response, out, length=1 << 20)
    return target


def _ensure_llama(root: Path, tag: str) -> Path:
    """Returns the directory holding `llama-server`; CUDA preferred, Vulkan when it cannot load."""
    binary_dir = root / f"llama-{tag}"
    for variant in (CUDA_VARIANT, VULKAN_VARIANT):
        name = f"llama-{tag}-bin-ubuntu-{variant}"
        if not (binary_dir / "llama-server").exists() or variant.startswith("vulkan"):
            archive = _download(f"{RELEASE}/{tag}/{name}.tar.gz", root / f"{name}.tar.gz")
            # Release archives are flat and both variants extract into the same directory.
            _sh(f"tar xzf {archive} -C {root}")
        if variant.startswith("cuda"):
            cudart = f"cudart-llama-{tag}-bin-ubuntu-{variant}"
            archive = _download(f"{RELEASE}/{tag}/{cudart}.tar.gz", root / f"{cudart}.tar.gz")
            _sh(f"tar xzf {archive} -C {root}")
            # RUNPATH is $ORIGIN: the CUDA runtime must sit next to the binaries, not in lib/.
            _sh(f"cp -f {root / cudart}/*.so* {binary_dir}/")
        probe = _sh(f"{binary_dir}/llama-server --list-devices", timeout=600, check=False)
        if probe.returncode == 0 and "CUDA0" in probe.stdout:
            return binary_dir
        if variant.startswith("cuda"):
            _say("CUDA build cannot enumerate the device: retrying with Vulkan")
    if not (binary_dir / "llama-server").is_file():
        raise RuntimeError(f"llama-server missing after unpacking into {binary_dir}")
    return binary_dir


def _start_server(binary_dir: Path, model: Path, port: int, log: Path, *, mode: str) -> None:
    """Idempotent: an answering server is reused, a stale one on the same port is replaced."""
    if _healthy(port):
        _say(f"llama-server already answers on {port}")
        return
    _kill_port(port)
    # The release is relocatable: run it from its own directory so `$ORIGIN` finds the libs.
    command = (
        f"cd {binary_dir} && setsid nohup ./llama-server -m {model} "
        f"{SERVER_FLAGS[mode]} --host 127.0.0.1 --port {port} "
        f"-c 8192 -np 1 -b 8192 -ub 8192 > {log} 2>&1 &"
    )
    _sh(command)
    deadline = time.monotonic() + HEALTH_TIMEOUT_S
    while time.monotonic() < deadline:
        if _healthy(port):
            _say(f"llama-server ({mode}) healthy on {port}")
            return
        time.sleep(2)
    tail = _sh(f"tail -30 {log}", check=False).stdout
    raise RuntimeError(f"llama-server did not become healthy in {HEALTH_TIMEOUT_S}s\n{tail}")


def _kill_port(port: int) -> None:
    """Only this port's server: the embedder and the reranker share the binary and the name.

    The `[l]` keeps the pattern from matching the `bash -c` that carries it, and the runner's
    own argv (`colab_eval_remote.py ... --port 8098`) has no `llama-server` in it.
    """
    _sh(f"pgrep -f -- '[l]lama-server.*--port {port}' | xargs -r kill", check=False)


def _start_and_warm(binary_dir: Path, model: Path, port: int, log: Path, *, mode: str) -> None:
    """One retry: b12015 has been seen to drop the connection to the very first request."""
    for attempt in range(2):
        _start_server(binary_dir, model, port, log, mode=mode)
        try:
            _warmup(port, mode)
            return
        except (urllib.error.URLError, OSError) as exc:
            if attempt:
                raise
            _say(f"warmup failed ({exc}); restarting llama-server once")
            _kill_port(port)
            time.sleep(3)


def _healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2):
            return True
    except (urllib.error.URLError, OSError):
        return False


def _warmup(port: int, mode: str) -> None:
    """First CUDA call JITs sm_75 PTX from the release build: pay it before the timer starts."""
    payload = (
        {"input": [WARMUP_TEXT]}
        if mode == "embed"
        else {"query": WARMUP_TEXT, "documents": [WARMUP_TEXT]}
    )
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{SERVER_PATHS[mode]}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    started = time.monotonic()
    with urllib.request.urlopen(request, timeout=600) as response:
        response.read()
    _say(f"warmup ({mode}) {time.monotonic() - started:.1f}s")


# --- stages ----------------------------------------------------------------


def _unpack(root: Path) -> Path:
    """Idempotent: a warm VM keeps its venv, its GGUFs and its llama.cpp build.

    The repo is always re-extracted: `--reuse` must not silently run last attempt's code.
    `.venv` and the models live outside the archive, so the overwrite is cheap.
    """
    repo = root / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    _sh(f"tar xzf {root / 'repo.tar.gz'} -C {repo}")
    corpus = root / "corpus"
    if not any(corpus.glob("*.jsonl")):
        # Arcnames already carry `corpus/`, so the archive unpacks next to the workdir.
        _sh(f"tar xzf {root / 'corpus.tar.gz'} -C {root}")
    return repo


def _eval_argv(args: argparse.Namespace, repo: Path, workdir: Path) -> list[str]:
    """Explicit argv for the second stage: `sys.argv` still carries `--stage bootstrap`."""
    spec = Path(args.spec)
    argv = [
        "--stage",
        "eval",
        "--workdir",
        str(workdir),
        "--corpus",
        str(workdir / "corpus"),
        "--port",
        str(args.port),
        "--rerank-port",
        str(args.rerank_port),
        "--answerer-url",
        args.answerer_url,
        "--answerer-model",
        args.answerer_model,
        "--answerer-key",
        args.answerer_key,
        "--answerer-session",
        args.answerer_session,
        "--answerer-extra-body",
        args.answerer_extra_body,
        "--split",
        args.split,
    ]
    if args.spec:
        argv += ["--spec", str(spec if spec.is_absolute() else (repo / spec).resolve())]
    if args.rerank_model:
        argv += ["--rerank-model", str(workdir / Path(args.rerank_model).name)]
    if args.jobs:
        argv += ["--jobs", str(workdir / Path(args.jobs).name)]
    if args.dataset:
        argv += ["--dataset", str(workdir / Path(args.dataset).name)]
    for flag, value in (
        ("--tokenizer", args.tokenizer),
        ("--embed-cache", args.embed_cache),
    ):
        if value:
            argv += [flag, str(Path(value) if Path(value).is_absolute() else workdir / value)]
    if args.spans_per_document:
        argv += ["--spans-per-document", str(args.spans_per_document)]
    if args.limit:
        argv += ["--limit", str(args.limit)]
    if args.k:
        argv += ["--k", str(args.k)]
    if args.answers:
        argv += ["--answers"]
    if args.trace:
        argv += ["--trace"]
    return argv


def _bootstrap(args: argparse.Namespace) -> int:
    root = Path(args.workdir)
    root.mkdir(parents=True, exist_ok=True)
    repo = _unpack(root)
    if not shutil.which("uv"):
        _sh("pip install -q uv", timeout=600)
    # Colab runs 3.13; pgserver ships wheels only up to cp312, so the venv is 3.12.
    _sh("uv python install 3.12", cwd=repo, timeout=900)
    _sh("uv sync --all-packages --python 3.12 --quiet", cwd=repo, timeout=1800)
    # pgserver is a Colab-only convenience: install it into the venv, not into the lock.
    _sh(f"uv pip install -q --python {repo / '.venv/bin/python'} pgserver", timeout=600)
    binary = _ensure_llama(root / "llama", args.tag)
    model = _download(args.model_url, root / "models" / Path(args.model_url).name)
    _start_and_warm(binary, model, args.port, root / "llama-server.log", mode="embed")
    if args.rerank_model:
        # Converted locally: the GGUF has no public HF repo, so the orchestrator uploads it.
        rerank_model = root / Path(args.rerank_model).name
        if not rerank_model.is_file():
            raise RuntimeError(f"reranker GGUF missing in the VM: {rerank_model}")
        _start_and_warm(
            binary, rerank_model, args.rerank_port, root / "llama-server-rerank.log", mode="rerank"
        )
    venv_python = repo / ".venv/bin/python"
    _say(f"bootstrap done, switching to {venv_python}")
    return subprocess.call([str(venv_python), __file__, *_eval_argv(args, repo, root)], cwd=root)


def _start_postgres(pgdata: Path) -> Any:
    """Embedded Postgres with pgvector; the caller keeps the handle alive for the whole run."""
    # Installed into the VM venv ad hoc (`uv pip install pgserver`): never a repo dependency.
    import pgserver  # pyright: ignore[reportMissingImports]

    _sh(f"rm -rf {pgdata}")
    server = pgserver.get_server(pgdata, cleanup_mode="delete")
    server.psql("SELECT 1")
    return server


def _patched_spec(
    source: Path,
    run_target: Path,
    public_target: Path,
    dsn: str,
    args: argparse.Namespace,
    *,
    table: str | None = None,
) -> Path:
    """The spec keeps plugin choice; only the live endpoints, DSN and secret are injected.

    Two files: `run_target` carries the real `api_key` for the run, `public_target` is what
    travels back to the laptop. The orchestrator only ever downloads the public one.
    """
    import copy

    import yaml

    spec = yaml.safe_load(source.read_text(encoding="utf-8"))
    for stage in spec.get("stages", []):
        config = stage.setdefault("config", {})
        port = stage.get("port")
        if port == "embedder":
            config["base_url"] = f"http://127.0.0.1:{args.port}"
        # Without an uploaded GGUF the spec's own `base_url` stays in charge.
        if port == "reranker" and args.rerank_model:
            config["base_url"] = f"http://127.0.0.1:{args.rerank_port}"
        if port == "store" and stage.get("plugin") == "pgvector":
            config["dsn"] = dsn
            if table:
                # One table per job: a suite must not let job N read job N-1's chunks.
                config["table"] = table
        if port == "answerer" and args.answerer_url:
            config["base_url"] = args.answerer_url
            config["model"] = args.answerer_model
            if args.answerer_key:
                config["api_key"] = args.answerer_key
            if args.answerer_session:
                # The gateway refuses a request without it: "MissingSessionID ... cannot be
                # routed efficiently" comes back as a plain 400.
                headers = dict(config.get("headers") or {})
                headers["x-opencode-session"] = args.answerer_session
                config["headers"] = headers
            extra = json.loads(args.answerer_extra_body or "{}")
            if extra:
                config["extra_body"] = extra
    run_target.write_text(
        yaml.safe_dump(spec, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    public = copy.deepcopy(spec)
    for stage in public.get("stages", []):
        config = stage.get("config") or {}
        if config.get("api_key"):
            config["api_key"] = REDACTED
    public_target.write_text(
        yaml.safe_dump(public, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    return run_target


def _eval_command(
    args: argparse.Namespace,
    spec: Path,
    status: dict[str, Any],
    job: dict[str, Any] | None = None,
) -> list[str]:
    """`ocrrag_eval run` argv; snapshot paths stay inside the VM except the snapshot itself.

    With `job` the per-run switches come from the job row instead of the flags, and the
    artifacts land in `results/<name>/` so the suite's jobs cannot overwrite each other.
    """
    workdir = Path(args.workdir)
    dataset = (job or {}).get("dataset") or args.dataset
    split = (job or {}).get("split", args.split)
    answers = bool((job or {}).get("answers", args.answers))
    trace = bool((job or {}).get("trace", args.trace))
    k = int((job or {}).get("k") or args.k or 0)
    limit = int((job or {}).get("limit") or args.limit or 0)
    target = workdir / "results" / job["name"] if job else workdir
    command = [
        str(Path(args.workdir) / "repo/.venv/bin/python"),
        "-m",
        "ocrrag_eval",
        "run",
        "--spec",
        str(spec),
        "--corpus",
        str(Path(args.corpus)),
        "--out",
        str(status["snapshot"]),
        "--spans-per-document",
        str(args.spans_per_document),
    ]
    if args.tokenizer:
        command += ["--tokenizer", args.tokenizer]
    if limit:
        command += ["--limit", str(limit)]
    if k:
        command += ["--k", str(k)]
    if args.embed_cache:
        command += ["--embed-cache", args.embed_cache]
    if dataset:
        # The command runs with cwd=repo, so a bare name from `jobs.json` must be anchored to
        # the workdir; a single-job run already passes an absolute path.
        dataset_path = Path(dataset)
        if not dataset_path.is_absolute():
            dataset_path = workdir / dataset_path
        command += [
            "--dataset",
            str(dataset_path),
            "--scores-out",
            str(target / "scores.jsonl"),
            "--predictions-out",
            str(target / "predictions.jsonl"),
            # Evidence quotes become chunk ids only after ingest, and merging slices needs the
            # resolved rows: `score` refuses a dataset whose relevance is still unresolved.
            "--dataset-out",
            str(target / "dataset.jsonl"),
        ]
    if split:
        command += ["--split", split]
    if answers:
        command += ["--answers", "--answer-scores-out", str(target / "answer-scores.jsonl")]
        if trace:
            command += ["--trace-out", str(target / "trace.jsonl")]
    return command


def _report_fields(stdout: str) -> dict[str, Any]:
    """The CLI prints one JSON report; the snapshot itself holds only per-question scores.

    Lines before it are warnings (`XDG_RUNTIME_DIR`), so the object is located by scanning
    for the first line that opens one, not by taking the first brace in the stream.
    """
    lines = stdout.splitlines()
    payload: dict[str, Any] = {}
    for start, line in enumerate(lines):
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads("\n".join(lines[start:]))
        except ValueError:
            continue
        break
    return {
        key: payload[key]
        for key in ("namespace", "questions", "metrics", "answer_metrics", "cache")
        if key in payload
    }


def _evaluate(args: argparse.Namespace, status: dict[str, Any]) -> int:
    root = Path(args.workdir)
    repo = root / "repo"
    if not args.corpus:
        raise ValueError("--corpus is required for the eval stage")
    server = _start_postgres(root / "pgdata")
    try:
        spec = _patched_spec(
            Path(args.spec), root / "spec.run.yaml", root / "spec.eval.yaml", server.get_uri(), args
        )
        command = _eval_command(args, spec, status)
        _say("$ " + " ".join(command))
        started = time.monotonic()
        completed = subprocess.run(command, cwd=repo, text=True, capture_output=True)
        status["eval_seconds"] = round(time.monotonic() - started, 1)
        print(completed.stdout.rstrip(), flush=True)
        if completed.returncode != 0:
            print(completed.stderr.rstrip(), flush=True)
            status["error"] = completed.stderr.strip()[-4000:]
        else:
            status.update(_report_fields(completed.stdout))
        return completed.returncode
    finally:
        server.cleanup()


def _write_status(workdir: Path, status: dict[str, Any]) -> None:
    (workdir / "status.json").write_text(
        json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _evaluate_suite(args: argparse.Namespace, status: dict[str, Any]) -> int:
    """Runs every job in `--jobs` against one Postgres and one pair of llama-servers.

    Each job gets its own store table and its own `results/<name>/` directory, so a suite is
    N independent measurements that happen to share a warm VM. `status.json` is rewritten
    after every job: a run that dies on a GPU quota still leaves the finished jobs readable.
    """
    root = Path(args.workdir)
    repo = root / "repo"
    payload = json.loads((root / args.jobs).read_text(encoding="utf-8"))
    jobs = payload["jobs"]
    results = root / "results"
    results.mkdir(exist_ok=True)
    server = _start_postgres(root / "pgdata")
    status["jobs"] = []
    try:
        for job in jobs:
            entry: dict[str, Any] = {"name": job["name"], "ok": False}
            status["jobs"].append(entry)
            status["current"] = job["name"]
            _write_status(root, status)
            target = results / job["name"]
            target.mkdir(parents=True, exist_ok=True)
            started = time.monotonic()
            try:
                table = "eval_" + re.sub(r"[^a-z0-9]+", "_", job["name"].lower()).strip("_")
                spec = _patched_spec(
                    repo / job["spec"],
                    root / "spec.run.yaml",
                    root / "spec.eval.yaml",
                    server.get_uri(),
                    args,
                    table=table,
                )
                command = _eval_command(
                    args, spec, {"snapshot": str(target / "snapshot.json")}, job
                )
                _say("$ " + " ".join(command))
                completed = subprocess.run(command, cwd=repo, text=True, capture_output=True)
                print(completed.stdout.rstrip(), flush=True)
                if completed.returncode != 0:
                    print(completed.stderr.rstrip(), flush=True)
                    entry["error"] = completed.stderr.strip()[-4000:]
                else:
                    entry.update(_report_fields(completed.stdout))
                    entry["ok"] = True
                    shutil.copy2(root / "spec.eval.yaml", target / "spec.eval.yaml")
            except Exception as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"
                entry["traceback"] = traceback.format_exc()[-4000:]
            entry["seconds"] = round(time.monotonic() - started, 1)
            _write_status(root, status)
            _say(f"job {job['name']}: ok={entry['ok']} seconds={entry['seconds']}")
            # Publish after every job: a VM that dies mid-suite must not take the finished
            # measurements with it, and the poller downloads this archive per verdict.
            _sh(f"tar czf {root / 'results.tar.gz'} -C {root} results", timeout=900)
            if not entry["ok"]:
                # One broken job must not throw away the warm VM and the finished jobs: the
                # rest still measures something, and `--only` can rerun just the failure.
                status.setdefault("failed", []).append(job["name"])
        status["current"] = ""
        if status.get("failed"):
            status["error"] = f"jobs failed: {', '.join(status['failed'])}"
            return 1
        return 0
    finally:
        server.cleanup()
        # One archive, whatever finished: the laptop gets partial progress after a crash.
        _sh(f"tar czf {root / 'results.tar.gz'} -C {root} results", timeout=900)


def _eval(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir)
    status: dict[str, Any] = {"ok": False, "snapshot": str(workdir / "snapshot.json")}
    started = time.monotonic()
    try:
        status["exit_code"] = (
            _evaluate_suite(args, status) if args.jobs else _evaluate(args, status)
        )
        status["ok"] = status["exit_code"] == 0
    except Exception as exc:  # the orchestrator needs a reason, not a traceback in ssh logs
        status["exit_code"] = 1
        status["error"] = f"{type(exc).__name__}: {exc}"
        status["traceback"] = traceback.format_exc()[-4000:]
    status["seconds"] = round(time.monotonic() - started, 1)
    _write_status(workdir, status)
    _say(f"eval finished: ok={status['ok']} seconds={status['seconds']}")
    return 0 if status["ok"] else 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("bootstrap", "eval"), default="bootstrap")
    parser.add_argument("--workdir", default="/content/eval")
    parser.add_argument(
        "--corpus", default="", help="filled by the bootstrap stage from the uploaded bundle"
    )
    parser.add_argument("--spec", default="")
    parser.add_argument(
        "--jobs",
        default="",
        help="suite JSON in the VM workdir: a list of {name, spec, dataset, split, answers}",
    )
    parser.add_argument("--tokenizer", default="")
    parser.add_argument("--embed-cache", default="")
    parser.add_argument("--spans-per-document", type=int, default=5)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--k", type=int, default=0)
    parser.add_argument("--port", type=int, default=8098)
    parser.add_argument("--rerank-port", type=int, default=8090)
    parser.add_argument(
        "--rerank-model",
        default="",
        help="reranker GGUF in the VM workdir; empty means no reranker server is started",
    )
    parser.add_argument("--dataset", default="", help="dataset JSONL in the VM workdir")
    parser.add_argument("--split", default="")
    parser.add_argument("--answers", action="store_true")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument(
        "--answerer-url",
        default="",
        help="OpenAI-compatible base URL; empty keeps the spec's own answerer config",
    )
    parser.add_argument("--answerer-model", default="")
    parser.add_argument("--answerer-key", default="")
    parser.add_argument("--answerer-session", default="")
    parser.add_argument(
        "--answerer-extra-body",
        default="",
        help='JSON merged into every chat body, e.g. {"thinking": {"type": "disabled"}}',
    )
    parser.add_argument("--tag", default=LLAMA_TAG)
    parser.add_argument(
        "--model-url",
        default=(
            "https://huggingface.co/p4ulbr4dl3y/giga-embeddings-instruct-480M-0826-GGUF"
            "/resolve/main/giga-embeddings-480m-0826-q8_0.gguf"
        ),
    )
    return parser


def main() -> int:
    args = _parser().parse_args()
    if not args.spec and not args.jobs:
        raise SystemExit("pass --spec or --jobs")
    if args.stage == "bootstrap":
        try:
            return _bootstrap(args)
        except Exception as exc:
            workdir = Path(args.workdir)
            workdir.mkdir(parents=True, exist_ok=True)
            _write_status(
                workdir,
                {
                    "ok": False,
                    "exit_code": 1,
                    "stage": "bootstrap",
                    "error": f"{type(exc).__name__}: {exc}",
                    "traceback": traceback.format_exc()[-4000:],
                },
            )
            _say(f"bootstrap failed: {exc}")
            return 1
    return _eval(args)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    sys.exit(main())
