"""One eval run inside a Colab VM: llama.cpp on the GPU, pgvector from `pgserver`, no docker.

Launched detached by `scripts/eval_colab.py`; not meant to be called by hand. Two stages:

    --stage bootstrap   system python, stdlib only: unpack the repo and corpus, `uv sync`,
                        fetch the llama.cpp CUDA build and the GGUF, start `llama-server`,
                        warm it up, then re-run this file with the venv interpreter
    --stage eval        venv python: `pgserver` in-process, patch the spec with the live DSN,
                        run `ocrrag_eval`, write `status.json`

Every wait is bounded and every failure lands in `status.json`: the orchestrator reads that
file instead of keeping a shell open, because `colab exec` drops long cells.
"""

from __future__ import annotations

import argparse
import json
import os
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


def _start_server(binary_dir: Path, model: Path, port: int, log: Path) -> None:
    """Idempotent: an answering server is reused, a stale one is replaced."""
    if _healthy(port):
        _say(f"llama-server already answers on {port}")
        return
    _sh("pgrep -f '^[.]/llama-server' | xargs -r kill", check=False)
    # The release is relocatable: run it from its own directory so `$ORIGIN` finds the libs.
    # Flags are the empirically stable set for giga on T4; `-b/-ub 2048` and the default four
    # slots made b12015 drop the connection mid-request.
    command = (
        f"cd {binary_dir} && setsid nohup ./llama-server -m {model} "
        f"--host 127.0.0.1 --port {port} --embeddings --pooling mean "
        f"-c 8192 -np 1 -b 8192 -ub 8192 > {log} 2>&1 &"
    )
    _sh(command)
    deadline = time.monotonic() + HEALTH_TIMEOUT_S
    while time.monotonic() < deadline:
        if _healthy(port):
            _say(f"llama-server healthy on {port}")
            return
        time.sleep(2)
    tail = _sh(f"tail -30 {log}", check=False).stdout
    raise RuntimeError(f"llama-server did not become healthy in {HEALTH_TIMEOUT_S}s\n{tail}")


def _start_and_warm(binary_dir: Path, model: Path, port: int, log: Path) -> None:
    """One retry: b12015 has been seen to drop the connection to the very first request."""
    for attempt in range(2):
        _start_server(binary_dir, model, port, log)
        try:
            _warmup(port)
            return
        except (urllib.error.URLError, OSError) as exc:
            if attempt:
                raise
            _say(f"warmup failed ({exc}); restarting llama-server once")
            _sh("pgrep -f '^[.]/llama-server' | xargs -r kill", check=False)
            time.sleep(3)


def _healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2):
            return True
    except (urllib.error.URLError, OSError):
        return False


def _warmup(port: int) -> None:
    """First CUDA call JITs sm_75 PTX from the release build: pay it before the timer starts."""
    body = json.dumps({"input": [WARMUP_TEXT]}).encode()
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/embeddings",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    started = time.monotonic()
    with urllib.request.urlopen(request, timeout=600) as response:
        response.read()
    _say(f"warmup {time.monotonic() - started:.1f}s")


# --- stages ----------------------------------------------------------------


def _unpack(root: Path) -> Path:
    """Idempotent: a warm VM keeps its venv, its GGUF and its llama.cpp build."""
    repo = root / "repo"
    if not (repo / "pyproject.toml").exists():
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
        "--spec",
        str(spec if spec.is_absolute() else (repo / spec).resolve()),
        "--corpus",
        str(workdir / "corpus"),
        "--port",
        str(args.port),
    ]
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
    _start_and_warm(binary, model, args.port, root / "llama-server.log")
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


def _patched_spec(source: Path, target: Path, dsn: str, port: int) -> Path:
    """The spec keeps plugin choice; only the live endpoint and DSN are injected."""
    import yaml

    spec = yaml.safe_load(source.read_text(encoding="utf-8"))
    for stage in spec.get("stages", []):
        if stage.get("port") == "embedder":
            stage.setdefault("config", {})["base_url"] = f"http://127.0.0.1:{port}"
        if stage.get("port") == "store" and stage.get("plugin") == "pgvector":
            stage.setdefault("config", {})["dsn"] = dsn
    target.write_text(yaml.safe_dump(spec, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return target


def _evaluate(args: argparse.Namespace, status: dict[str, Any]) -> int:
    root = Path(args.workdir)
    repo = root / "repo"
    if not args.corpus:
        raise ValueError("--corpus is required for the eval stage")
    server = _start_postgres(root / "pgdata")
    try:
        spec = _patched_spec(Path(args.spec), root / "spec.eval.yaml", server.get_uri(), args.port)
        command = [
            str(repo / ".venv/bin/python"),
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
        if args.limit:
            command += ["--limit", str(args.limit)]
        if args.k:
            command += ["--k", str(args.k)]
        if args.embed_cache:
            command += ["--embed-cache", args.embed_cache]
        _say("$ " + " ".join(command))
        started = time.monotonic()
        completed = subprocess.run(command, cwd=repo, text=True, capture_output=True)
        status["eval_seconds"] = round(time.monotonic() - started, 1)
        print(completed.stdout.rstrip(), flush=True)
        if completed.returncode != 0:
            print(completed.stderr.rstrip(), flush=True)
            status["error"] = completed.stderr.strip()[-4000:]
        return completed.returncode
    finally:
        server.cleanup()


def _write_status(workdir: Path, status: dict[str, Any]) -> None:
    (workdir / "status.json").write_text(
        json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _eval(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir)
    status: dict[str, Any] = {"ok": False, "snapshot": str(workdir / "snapshot.json")}
    started = time.monotonic()
    try:
        status["exit_code"] = _evaluate(args, status)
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
    parser.add_argument("--spec", required=True)
    parser.add_argument("--tokenizer", default="")
    parser.add_argument("--embed-cache", default="")
    parser.add_argument("--spans-per-document", type=int, default=5)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--k", type=int, default=0)
    parser.add_argument("--port", type=int, default=8098)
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
