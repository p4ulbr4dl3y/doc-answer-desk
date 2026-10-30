"""Run one eval on a Colab GPU VM: llama.cpp embedder + `pgserver` pgvector, no docker.

    python scripts/eval_colab.py --corpus ~/work/corpus/distill-ocr/subset30 \\
        --tokenizer ~/models/gguf/tokenizer-giga.json

The pipeline's heavy stages are HTTP clients, so the VM only has to host three things:
`llama-server` on the T4, an embedded Postgres with pgvector, and the harness itself. The
orchestrator never keeps a shell open (`colab exec` drops long cells) and never tunnels the
corpus through ssh (0.65 MiB/s): the work happens in `/content/eval`, only the snapshot
travels back.

Stages, all visible in `--out/run.log` of the VM and mirrored locally:

    preflight  `colab` present, token cached, session free (or `--reuse`)
    bundle     `git ls-files` view of this worktree + corpus + tokenizer, uploaded once
    launch     `scripts/colab_eval_remote.py` detached under system python; bootstrap does
               `uv sync`, fetches llama.cpp CUDA + the GGUF, starts the server, warms it up
               and re-runs the same file under `.venv/bin/python` for the eval
    poll       `status.json` from the VM, one line per poll
    collect    snapshot, status, spec, log and embed cache into `--out`; stop the VM

GPU math on a T4: an eval needs the embedder, not the rasteriser. `--spec` therefore defaults
to `replay-giga.yaml` (recorded OCR pages) - the `smoke` spec has no model to accelerate.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REMOTE_DIR = "/content/eval"
POLL_INTERVAL_S = 30.0
DEFAULT_MODEL = (
    "https://huggingface.co/p4ulbr4dl3y/giga-embeddings-instruct-480M-0826-GGUF"
    "/resolve/main/giga-embeddings-480m-0826-q8_0.gguf"
)


def _say(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def _run(
    command: list[str], *, timeout: float | None = 600.0, quiet: bool = False
) -> subprocess.CompletedProcess[str]:
    if not quiet:
        _say("$ " + shlex.join(command))
    result = subprocess.run(command, text=True, capture_output=True, timeout=timeout)
    if quiet:
        return result
    if result.stdout.strip():
        print(result.stdout.rstrip(), flush=True)
    if result.stderr.strip():
        print(result.stderr.rstrip(), flush=True)
    return result


def _checked(command: list[str], *, timeout: float | None = 600.0) -> str:
    result = _run(command, timeout=timeout)
    if result.returncode != 0:
        raise SystemExit(f"command failed ({result.returncode}): {shlex.join(command)}")
    return result.stdout


def _colab(*args: str, timeout: float | None = 600.0) -> str:
    return _checked(["colab", *args], timeout=timeout)


# --- preflight -------------------------------------------------------------


def _preflight(args: argparse.Namespace) -> None:
    """Fails before any download: a missing CLI or a missing token costs minutes to discover."""
    if subprocess.run(["sh", "-c", "command -v colab"], capture_output=True).returncode != 0:
        raise SystemExit("colab CLI not found: uv tool install google-colab-cli")
    if not (Path.home() / ".config/colab-cli/token.json").exists():
        raise SystemExit(
            "colab auth missing. Run `colab new --gpu T4` once, open the printed link in a "
            "browser, paste the code back; the token lands in ~/.config/colab-cli/token.json."
        )
    if not Path(args.corpus).is_dir():
        raise SystemExit(f"corpus directory not found: {args.corpus}")
    if not (ROOT / args.spec).exists():
        raise SystemExit(f"spec not found in the repo: {args.spec}")
    if args.tokenizer and not Path(args.tokenizer).is_file():
        raise SystemExit(f"tokenizer not found: {args.tokenizer}")


def _session_exists(name: str) -> bool:
    """`colab status` exits 0 for an unknown session; the message is the only signal."""
    result = subprocess.run(
        ["colab", "status", "-s", name], text=True, capture_output=True, timeout=120
    )
    return "not found" not in (result.stdout + result.stderr).lower()


# --- bundle ----------------------------------------------------------------


def _bundle_repo(target: Path) -> Path:
    """The worktree as git sees it: tracked files plus untracked ones, never `.venv`."""
    listing = subprocess.run(
        ["git", "ls-files", "-z", "-co", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout
    names = [item.decode() for item in listing.split(b"\0") if item]
    with tarfile.open(target, "w:gz") as archive:
        for name in names:
            path = ROOT / name
            if path.is_file():
                archive.add(path, arcname=name)
    _say(f"repo bundle: {target.stat().st_size // 1024} KiB, {len(names)} files")
    return target


def _bundle_dir(source: Path, target: Path, arcname: str) -> Path:
    """Directory bundled under a stable name so the VM can extract it over itself."""
    with tarfile.open(target, "w:gz") as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                archive.add(path, arcname=f"{arcname}/{path.relative_to(source)}")
    _say(f"{arcname} bundle: {target.stat().st_size // 1024} KiB")
    return target


# --- remote control --------------------------------------------------------


def _exec(session: str, code: str) -> str:
    """Runs a short cell; long cells die on the client timeout, so this is only for control."""
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as cell:
        cell.write(code)
        path = Path(cell.name)
    try:
        return _colab("exec", "-s", session, "-f", str(path), "--timeout", "120")
    except subprocess.TimeoutExpired:
        # The CLI occasionally hangs on connect while the runtime is busy; one retry is enough.
        _say("colab exec timed out, retrying once")
        return _colab("exec", "-s", session, "-f", str(path), "--timeout", "120")
    finally:
        path.unlink(missing_ok=True)


def _launch(session: str, remote_args: list[str]) -> None:
    """Detached on purpose: the kernel must not own the process, and the VM must not wait."""
    # `python3`, not `sys.executable`: this string is evaluated in the VM kernel, while the
    # orchestrator runs on the host (whose venv does not exist there).
    command = ["python3", f"{REMOTE_DIR}/colab_eval_remote.py", *remote_args]
    inner = shlex.join(command) + f" > {REMOTE_DIR}/run.log 2>&1; echo $? > {REMOTE_DIR}/run.exit"
    code = (
        "import subprocess\n"
        f"cmd = ['/usr/bin/env', 'setsid', 'nohup', 'bash', '-lc', {inner!r}]\n"
        "subprocess.Popen(cmd, cwd='/content/eval', start_new_session=True,\n"
        "                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "print('__LAUNCHED__')\n"
    )
    output = _exec(session, code)
    if "__LAUNCHED__" not in output:
        raise SystemExit(f"launch failed:\n{output}")


def _wait(session: str, out: Path, timeout_min: float) -> dict[str, Any]:
    """Polls the runtime's filesystem, not its kernel: an idle kernel must not stall the run."""
    deadline = time.monotonic() + timeout_min * 60
    log_path = out / "run.log"
    seen = 0
    while True:
        if _download(session, f"{REMOTE_DIR}/run.log", log_path):
            lines = log_path.read_text(errors="replace").splitlines()
            for line in lines[seen:]:
                print(f"    | {line}", flush=True)
            seen = len(lines)
        status_path = out / "status.json"
        if _download(session, f"{REMOTE_DIR}/status.json", status_path):
            status: dict[str, Any] = json.loads(status_path.read_text(encoding="utf-8"))
            return status
        if _download(session, f"{REMOTE_DIR}/run.exit", out / "run.exit"):
            code = (out / "run.exit").read_text(encoding="utf-8").strip()
            raise SystemExit(f"remote runner exited with {code} without a status; see run.log")
        if time.monotonic() > deadline:
            raise SystemExit(f"timed out after {timeout_min} min; session left for inspection")
        time.sleep(POLL_INTERVAL_S)


def _download(session: str, remote: str, local: Path) -> bool:
    """Absent files are normal (a log before launch, an embed cache), so failures stay quiet."""
    local.parent.mkdir(parents=True, exist_ok=True)
    result = _run(["colab", "download", "-s", session, remote, str(local)], quiet=True)
    return result.returncode == 0 and local.exists()


# --- main ------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--corpus", required=True, help="local corpus directory to upload")
    parser.add_argument("--spec", default="configs/experiments/replay-giga.yaml")
    parser.add_argument("--tokenizer", default="", help="tokenizer JSON for chunk sizing")
    parser.add_argument("--session", default="eval", help="Colab session name")
    parser.add_argument("--gpu", default="T4", help="T4, L4, A100, ...")
    parser.add_argument("--out", default=".eval/colab", help="local directory for artifacts")
    parser.add_argument("--spans-per-document", type=int, default=5)
    parser.add_argument("--limit", type=int, default=0, help="documents to ingest, 0 = all")
    parser.add_argument("--k", type=int, default=0, help="retrieval depth, 0 = spec default")
    parser.add_argument(
        "--embed-cache",
        default="",
        help="local sqlite cache; uploaded if it exists, downloaded back afterwards",
    )
    parser.add_argument("--tag", default="b12015", help="llama.cpp release tag")
    parser.add_argument("--model-url", default=DEFAULT_MODEL)
    parser.add_argument("--port", type=int, default=8098)
    parser.add_argument("--timeout-min", type=float, default=120.0)
    parser.add_argument("--reuse", action="store_true", help="reuse an existing session")
    parser.add_argument("--keep-session", action="store_true", help="do not stop the VM")
    parser.add_argument("--dry-run", action="store_true", help="print the plan, touch nothing")
    return parser


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    out = Path(args.out).resolve()
    remote_args = [
        "--workdir",
        REMOTE_DIR,
        "--spec",
        args.spec,
        "--spans-per-document",
        str(args.spans_per_document),
        "--port",
        str(args.port),
        "--tag",
        args.tag,
        "--model-url",
        args.model_url,
    ]
    for flag, value in (("--tokenizer", args.tokenizer), ("--embed-cache", args.embed_cache)):
        if value:
            remote_args += [flag, Path(value).name]
    if args.limit:
        remote_args += ["--limit", str(args.limit)]
    if args.k:
        remote_args += ["--k", str(args.k)]

    if args.dry_run:
        _say(f"session {args.session!r} on {args.gpu}, artifacts -> {out}")
        _say("remote: " + shlex.join(["python3", "colab_eval_remote.py", *remote_args]))
        return 0

    _preflight(args)
    out.mkdir(parents=True, exist_ok=True)
    staging = out / "staging"
    staging.mkdir(exist_ok=True)
    _bundle_repo(staging / "repo.tar.gz")
    _bundle_dir(Path(args.corpus).resolve(), staging / "corpus.tar.gz", "corpus")

    exists = _session_exists(args.session)
    if exists and not args.reuse:
        raise SystemExit(
            f"session {args.session!r} already exists: pass --reuse to use it, "
            f"or `colab stop -s {args.session}` first"
        )
    if not exists:
        _say(f"creating session {args.session!r} on {args.gpu}")
        _colab("new", "-s", args.session, "--gpu", args.gpu, timeout=None)

    # A warm VM keeps its venv and its models; a fresh attempt still needs a clean verdict.
    _exec(
        args.session,
        "import pathlib\n"
        "root = pathlib.Path('/content/eval')\n"
        "root.mkdir(parents=True, exist_ok=True)\n"
        "for name in ('status.json', 'run.exit', 'run.log'):\n"
        "    (root / name).unlink(missing_ok=True)\n"
        "print('__CLEANED__')\n",
    )

    _colab(
        "upload",
        str(staging / "repo.tar.gz"),
        f"{REMOTE_DIR}/repo.tar.gz",
        "-s",
        args.session,
        timeout=None,
    )
    _colab(
        "upload",
        str(staging / "corpus.tar.gz"),
        f"{REMOTE_DIR}/corpus.tar.gz",
        "-s",
        args.session,
        timeout=None,
    )
    _colab(
        "upload",
        str(ROOT / "scripts/colab_eval_remote.py"),
        f"{REMOTE_DIR}/colab_eval_remote.py",
        "-s",
        args.session,
    )
    for flag in (args.tokenizer, args.embed_cache):
        if flag and Path(flag).is_file():
            _colab(
                "upload", flag, f"{REMOTE_DIR}/{Path(flag).name}", "-s", args.session, timeout=None
            )

    # A stale verdict from a previous attempt must not shadow the new one.
    for stale in ("status.json", "run.exit"):
        (out / stale).unlink(missing_ok=True)

    _launch(args.session, remote_args)
    _say(f"remote eval started, polling every {POLL_INTERVAL_S:.0f}s")
    status = _wait(args.session, out, args.timeout_min)

    for remote, local in (
        ("snapshot.json", out / "snapshot.json"),
        ("spec.eval.yaml", out / "spec.eval.yaml"),
        ("run.log", out / "run.log"),
    ):
        _download(args.session, f"{REMOTE_DIR}/{remote}", local)
    if args.embed_cache:
        _download(
            args.session, f"{REMOTE_DIR}/{Path(args.embed_cache).name}", Path(args.embed_cache)
        )

    if not args.keep_session and status.get("ok"):
        _say(f"stopping session {args.session!r}")
        _colab("stop", "-s", args.session, timeout=None)

    if not status.get("ok"):
        _say(f"eval failed: {status.get('error') or status.get('exit_code')}")
        _say(f"session {args.session!r} left running: inspect with --reuse, then stop it")
        return 1
    _say(f"eval ok in {status.get('eval_seconds')}s, snapshot -> {out / 'snapshot.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
