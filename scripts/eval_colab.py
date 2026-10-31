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
               `uv sync`, fetches llama.cpp CUDA + the GGUFs, starts the servers, warms them
               up and re-runs the same file under `.venv/bin/python` for the eval
    poll       `status.json` from the VM, one line per poll
    collect    snapshot, status, redacted spec, log and embed cache into `--out`; stop the VM

GPU math on a T4: an eval needs the embedder, not the rasteriser. `--spec` therefore defaults
to `replay-giga.yaml` (recorded OCR pages) - the `smoke` spec has no model to accelerate.

`--answers` adds the agent stage: the answerer is a remote OpenAI-compatible endpoint, so the
GPU accelerates only the embedder and the reranker, and the run is provider-latency-bound.
The API key is read from `--answerer-key` or `~/.local/share/opencode/auth.json`, passed on
the VM command line only, and the downloaded spec has it replaced with `<redacted>`.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REMOTE_DIR = "/content/eval"
POLL_INTERVAL_S = 30.0
# Colab's contents API answers 400 for a 154 MiB body and drops 8 MiB bodies when the
# runtime proxy is under load; 4 MiB parts go through where 32 MiB did not.
UPLOAD_CHUNK_BYTES = int(os.environ.get("COLAB_UPLOAD_CHUNK_MB", "4")) * 1024 * 1024
# Parts are independent files with retries of their own, so several can travel at once; the
# runtime proxy throttles one connection, not the link.
UPLOAD_PARALLEL = max(1, int(os.environ.get("COLAB_UPLOAD_PARALLEL", "4")))
DEFAULT_MODEL = (
    "https://huggingface.co/p4ulbr4dl3y/giga-embeddings-instruct-480M-0826-GGUF"
    "/resolve/main/giga-embeddings-480m-0826-q8_0.gguf"
)
# Converted from `sshalimov04/ru-reranker-edge-150m` by llama.cpp: no public GGUF repo, so the
# file is uploaded from the laptop instead of downloaded in the VM.
DEFAULT_RERANK_MODEL = Path("~/rrk-lab/edge150m-Q8_0.gguf")
DEFAULT_ANSWERER_URL = "https://opencode.ai/inference/go/openai"
DEFAULT_ANSWERER_MODEL = "deepseek-v4.1-flash"
# The Go gateway answers 400 `MissingSessionID` without it; the value only needs to be stable.
DEFAULT_ANSWERER_SESSION = "ses_ocrrag_colab_eval"
# The gateway reasons by default: 38 prompt / 13 completion tokens on a one-word probe, and
# `reasoning_tokens: 10` of them. Off, the same probe is 12/2.
DEFAULT_ANSWERER_EXTRA_BODY = '{"thinking": {"type": "disabled"}}'
AUTH_FILE = Path("~/.local/share/opencode/auth.json")
# Artifacts the harness writes next to the snapshot; downloaded when they were requested.
ARTIFACTS: dict[str, str] = {
    "scores": "scores.jsonl",
    "predictions": "predictions.jsonl",
    "answer_scores": "answer-scores.jsonl",
    "trace": "trace.jsonl",
}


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
    if args.dataset and not Path(args.dataset).is_file():
        raise SystemExit(f"dataset not found: {args.dataset}")
    if args.questions and not args.dataset:
        raise SystemExit("--questions needs --dataset")
    if args.rerank_model and not Path(args.rerank_model).expanduser().is_file():
        raise SystemExit(f"reranker GGUF not found: {args.rerank_model}")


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


def _spec_ports(spec: Path) -> set[str]:
    """Which stages the spec wires in: the uploads depend on it, not on the flags."""
    import yaml

    payload = yaml.safe_load((ROOT / spec).read_text(encoding="utf-8")) or {}
    return {str(stage.get("port")) for stage in payload.get("stages", [])}


def _slice_dataset(source: Path, target: Path, questions: int, split: str) -> Path:
    """Even stride over the side being measured: a short slice must not be one document."""
    rows = [
        json.loads(line) for line in source.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    if split:
        # Slice the side that is measured; `--split` still travels to the harness, where it
        # has nothing left to filter.
        rows = [row for row in rows if row.get("split") == split]
    if questions and questions < len(rows):
        step = len(rows) / questions
        rows = [rows[int(index * step)] for index in range(questions)]
    target.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8"
    )
    _say(f"dataset slice: {len(rows)} questions -> {target.name}")
    return target


def _answerer_key(explicit: str) -> str:
    """`opencode-go` key from the local auth file; never written into the repo bundle."""
    if explicit:
        return explicit
    try:
        payload = json.loads(AUTH_FILE.expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"no --answerer-key and no readable {AUTH_FILE}: {exc}") from exc
    key = (payload.get("opencode-go") or {}).get("key")
    if not key:
        raise SystemExit(f"{AUTH_FILE} has no opencode-go.key: pass --answerer-key")
    return str(key)


# --- remote control --------------------------------------------------------


def _exec(session: str, code: str) -> str:
    """Runs a short cell; long cells die on the client timeout, so this is only for control."""
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as cell:
        cell.write(code)
        path = Path(cell.name)
    try:
        for attempt in (1, 2, 3):
            try:
                return _colab("exec", "-s", session, "-f", str(path), "--timeout", "120")
            except (subprocess.TimeoutExpired, SystemExit) as exc:
                # The CLI hangs or drops the socket while the runtime is busy; the cells sent
                # through here are idempotent, so a retry costs seconds.
                if attempt == 3:
                    raise
                _say(f"colab exec failed ({type(exc).__name__}), retrying")
                time.sleep(5 * attempt)
    finally:
        path.unlink(missing_ok=True)
    raise SystemExit("colab exec failed three times")


def _launch(session: str, remote_args: list[str]) -> None:
    """Detached on purpose: the kernel must not own the process, and the VM must not wait."""
    # `python3`, not `sys.executable`: this string is evaluated in the VM kernel, while the
    # orchestrator runs on the host (whose venv does not exist there).
    command = ["python3", f"{REMOTE_DIR}/colab_eval_remote.py", *remote_args]
    inner = shlex.join(command) + f" > {REMOTE_DIR}/run.log 2>&1; echo $? > {REMOTE_DIR}/run.exit"
    code = (
        "import pathlib, subprocess\n"
        # A retried cell must not start a second runner: the bootstrap stage downloads and
        # `uv sync`s, and two of those race over the same venv.
        "running = subprocess.run(['pgrep', '-f', '[c]olab_eval_remote.py'],\n"
        "                         capture_output=True, text=True).stdout.strip()\n"
        "if not running:\n"
        "    # A reused VM still holds the previous attempt's verdict; the poll must not read it.\n"
        "    for name in ('status.json', 'run.exit'):\n"
        f"        pathlib.Path({REMOTE_DIR!r}, name).unlink(missing_ok=True)\n"
        f"    cmd = ['/usr/bin/env', 'setsid', 'nohup', 'bash', '-lc', {inner!r}]\n"
        "    subprocess.Popen(cmd, cwd='/content/eval', start_new_session=True,\n"
        "                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "print('__LAUNCHED__')\n"
    )
    output = _exec(session, code)
    if "__LAUNCHED__" not in output:
        raise SystemExit(f"launch failed:\n{output}")


def _status_cell(session: str) -> dict[str, Any] | None:
    """Second opinion through the kernel: `colab download` fails transiently on a busy VM."""
    output = _exec(
        session,
        "import base64, pathlib\n"
        f"path = pathlib.Path({REMOTE_DIR!r}) / 'status.json'\n"
        "data = path.read_bytes() if path.is_file() else b''\n"
        "print('__STATUS__' + base64.b64encode(data).decode())\n",
    )
    for line in output.splitlines():
        if line.startswith("__STATUS__"):
            return json.loads(base64.b64decode(line[len("__STATUS__") :]))
    return None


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
            return json.loads(status_path.read_text(encoding="utf-8"))
        if _download(session, f"{REMOTE_DIR}/run.exit", out / "run.exit"):
            # The runner writes `status.json` before it exits, so a failed download here is a
            # transport hiccup, not a missing verdict: retry, then read it through a cell.
            time.sleep(3)
            if _download(session, f"{REMOTE_DIR}/status.json", status_path):
                return json.loads(status_path.read_text(encoding="utf-8"))
            status = _status_cell(session)
            if status is not None:
                return status
            code = (out / "run.exit").read_text(encoding="utf-8").strip()
            raise SystemExit(f"remote runner exited with {code} without a status; see run.log")
        if time.monotonic() > deadline:
            raise SystemExit(f"timed out after {timeout_min} min; session left for inspection")
        time.sleep(POLL_INTERVAL_S)


def _with_retries(action: Any, description: str, attempts: int = 6, backoff: float = 5.0) -> Any:
    """Colab's contents API drops connections under load; one failure is noise, not a verdict.

    Every action wrapped here is idempotent (same target path), so re-running it after an
    `SSLEOFError` cannot corrupt the VM's copy of a file.
    """
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except SystemExit:
            if attempt == attempts:
                raise
            _say(f"{description} failed (attempt {attempt}/{attempts}), retrying")
            time.sleep(backoff * attempt)
    return None


def _upload(session: str, local: Path, remote: str) -> None:
    """One file, split into parts the contents API accepts and rejoined in the VM.

    `colab upload` answers 400 for a 154 MiB body: the GGUF travels in 32 MiB parts and is
    concatenated by a short cell. The sha256 of the rejoined file is compared here, so a
    truncated part fails loudly instead of loading a corrupt model.

    Each part is retried on its own and skipped when the VM already holds it: a flaky link
    then costs one part, not the whole 155 MiB, and a rerun resumes where it stopped.
    """
    if local.stat().st_size <= UPLOAD_CHUNK_BYTES:
        _with_retries(
            lambda: _colab("upload", str(local), remote, "-s", session, timeout=None),
            f"upload {local.name}",
        )
        return
    parts = _split_file(local)
    target = Path(remote).name
    pending = []
    for part in parts:
        name = f"{target}.{part.name}"
        if _remote_has(session, name):
            _say(f"{name}: already in the VM, skipping")
            continue
        pending.append((part, name))

    def _send(part: Path, name: str) -> None:
        _with_retries(
            lambda: _colab(
                "upload", str(part), f"{remote}.{part.name}", "-s", session, timeout=None
            ),
            f"upload {name}",
        )

    started = time.monotonic()
    if UPLOAD_PARALLEL > 1 and len(pending) > 1:
        _say(f"{len(pending)} parts with {UPLOAD_PARALLEL} uploads at a time")
        with ThreadPoolExecutor(max_workers=UPLOAD_PARALLEL) as pool:
            for future in [pool.submit(_send, part, name) for part, name in pending]:
                future.result()
        _say(f"uploaded {len(pending)} parts in {time.monotonic() - started:.0f}s")
    else:
        for part, name in pending:
            _send(part, name)
    _say(f"rejoining {len(parts)} parts into {target}")
    cell = (
        "import hashlib, pathlib\n"
        f"root = pathlib.Path({REMOTE_DIR!r})\n"
        f"parts = sorted(root.glob({target + '.part-*'!r}))\n"
        f"target = root / {target!r}\n"
        "with target.open('wb') as out:\n"
        "    for part in parts:\n"
        "        out.write(part.read_bytes())\n"
        "        part.unlink()\n"
        "print('__SHA256__', hashlib.sha256(target.read_bytes()).hexdigest())\n"
    )
    output = _with_retries(lambda: _exec(session, cell), f"rejoin {target}")
    if hashlib.sha256(local.read_bytes()).hexdigest() not in output:
        raise SystemExit(f"uploaded {target} does not match its local sha256:\n{output}")


def _split_file(source: Path) -> list[Path]:
    """Ordered parts in a side directory: `part-000`, `part-001`, ... sorts correctly."""
    parts_dir = source.parent / f"{source.name}.parts"
    parts_dir.mkdir(exist_ok=True)
    for stale in parts_dir.glob("part-*"):
        stale.unlink()
    _run(
        [
            "split",
            "-b",
            str(UPLOAD_CHUNK_BYTES),
            "-d",
            "-a",
            "3",
            str(source),
            str(parts_dir / "part-"),
        ],
        quiet=True,
    )
    return sorted(parts_dir.glob("part-*"))


def _download(session: str, remote: str, local: Path) -> bool:
    """Absent files are normal (a log before launch, an embed cache), so failures stay quiet."""
    local.parent.mkdir(parents=True, exist_ok=True)
    result = _run(["colab", "download", "-s", session, remote, str(local)], quiet=True)
    return result.returncode == 0 and local.exists()


def _remote_has(session: str, name: str) -> bool:
    """Skips a 162 MiB upload when a reused VM still holds the file."""
    result = _run(["colab", "ls", REMOTE_DIR, "-s", session], quiet=True)
    if result.returncode != 0:
        return False
    return any(line.split() and line.split()[-1] == name for line in result.stdout.splitlines())


# --- main ------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--corpus", required=True, help="local corpus directory to upload")
    parser.add_argument("--spec", default="configs/experiments/replay-giga.yaml")
    parser.add_argument("--tokenizer", default="", help="tokenizer JSON for chunk sizing")
    parser.add_argument("--dataset", default="", help="golden-set JSONL to score")
    parser.add_argument("--split", default="", choices=("", "dev", "heldout"))
    parser.add_argument(
        "--questions", type=int, default=0, help="keep an even slice of N dataset questions"
    )
    parser.add_argument(
        "--answers",
        action="store_true",
        help="run the answerer too; the spec must carry an answerer stage",
    )
    parser.add_argument("--answerer-url", default=DEFAULT_ANSWERER_URL)
    parser.add_argument("--answerer-model", default=DEFAULT_ANSWERER_MODEL)
    parser.add_argument(
        "--answerer-key", default="", help="default: opencode-go.key from the local auth file"
    )
    parser.add_argument("--answerer-session", default=DEFAULT_ANSWERER_SESSION)
    parser.add_argument(
        "--answerer-extra-body",
        default=DEFAULT_ANSWERER_EXTRA_BODY,
        help="JSON merged into every chat body; an empty string disables it",
    )
    parser.add_argument("--trace", action="store_true", help="download the answerer transcript")
    parser.add_argument(
        "--rerank-model",
        default="",
        help=f"local reranker GGUF to upload; default {DEFAULT_RERANK_MODEL} when the spec reranks",
    )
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
    parser.add_argument("--rerank-port", type=int, default=8090)
    parser.add_argument("--timeout-min", type=float, default=120.0)
    parser.add_argument("--reuse", action="store_true", help="reuse an existing session")
    parser.add_argument("--keep-session", action="store_true", help="do not stop the VM")
    parser.add_argument("--dry-run", action="store_true", help="print the plan, touch nothing")
    return parser


def _public(remote_args: list[str]) -> list[str]:
    """Same argv with the answerer key masked: `--dry-run` output ends up in shell history."""
    masked = list(remote_args)
    for index, item in enumerate(masked[:-1]):
        if item == "--answerer-key" and masked[index + 1]:
            masked[index + 1] = "<redacted>"
    return masked


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    out = Path(args.out).resolve()
    ports = _spec_ports(Path(args.spec))
    if args.answers and "answerer" not in ports:
        raise SystemExit(f"spec {args.spec} has no answerer stage: --answers needs one")
    if not args.answers and "answerer" in ports:
        raise SystemExit(
            f"spec {args.spec} carries an answerer: pass --answers, or use a retrieval-only spec"
        )
    rerank = Path(args.rerank_model).expanduser() if args.rerank_model else None
    if rerank is None and "reranker" in ports:
        rerank = DEFAULT_RERANK_MODEL.expanduser()
    if rerank is not None and not rerank.is_file():
        raise SystemExit(f"spec {args.spec} reranks but no GGUF at {rerank}: pass --rerank-model")
    rerank_file = rerank if rerank is not None else None
    key = _answerer_key(args.answerer_key) if args.answers else ""

    remote_args = [
        "--workdir",
        REMOTE_DIR,
        "--spec",
        args.spec,
        "--spans-per-document",
        str(args.spans_per_document),
        "--port",
        str(args.port),
        "--rerank-port",
        str(args.rerank_port),
        "--tag",
        args.tag,
        "--model-url",
        args.model_url,
        "--answerer-url",
        args.answerer_url if args.answers else "",
        "--answerer-model",
        args.answerer_model,
        "--answerer-key",
        key,
        "--answerer-session",
        args.answerer_session,
        "--answerer-extra-body",
        args.answerer_extra_body,
        "--split",
        args.split,
    ]
    if rerank_file is not None:
        remote_args += ["--rerank-model", rerank_file.name]
    if args.dataset:
        remote_args += ["--dataset", "dataset.jsonl"]
    for flag, value in (("--tokenizer", args.tokenizer), ("--embed-cache", args.embed_cache)):
        if value:
            remote_args += [flag, Path(value).name]
    if args.limit:
        remote_args += ["--limit", str(args.limit)]
    if args.k:
        remote_args += ["--k", str(args.k)]
    if args.answers:
        remote_args += ["--answers"]
        if args.trace:
            remote_args += ["--trace"]

    if args.dry_run:
        _say(f"session {args.session!r} on {args.gpu}, artifacts -> {out}")
        _say("remote: " + shlex.join(["python3", "colab_eval_remote.py", *_public(remote_args)]))
        return 0

    _preflight(args)
    out.mkdir(parents=True, exist_ok=True)
    staging = out / "staging"
    staging.mkdir(exist_ok=True)
    _bundle_repo(staging / "repo.tar.gz")
    _bundle_dir(Path(args.corpus).resolve(), staging / "corpus.tar.gz", "corpus")
    dataset: Path | None = None
    if args.dataset:
        dataset = Path(args.dataset).resolve()
        if args.questions:
            dataset = _slice_dataset(dataset, staging / "dataset.jsonl", args.questions, args.split)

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
    if dataset is not None:
        # Fixed remote name: the runner's argv already says `dataset.jsonl`.
        _colab(
            "upload", str(dataset), f"{REMOTE_DIR}/dataset.jsonl", "-s", args.session, timeout=None
        )
    # 162 MiB over the tunnel is minutes: a reused session already has the file.
    if rerank_file is not None and not _remote_has(args.session, rerank_file.name):
        size_mib = rerank_file.stat().st_size // 1048576
        _say(f"uploading reranker GGUF {rerank_file.name} ({size_mib} MiB)")
        _upload(args.session, rerank_file, f"{REMOTE_DIR}/{rerank_file.name}")
        shutil.rmtree(staging / f"{rerank_file.name}.parts", ignore_errors=True)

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
    wanted = ["scores", "predictions"]
    wanted += (["answer_scores"] + (["trace"] if args.trace else [])) if args.answers else []
    for name in wanted:
        if not _download(args.session, f"{REMOTE_DIR}/{ARTIFACTS[name]}", out / ARTIFACTS[name]):
            _say(f"warning: {ARTIFACTS[name]} was not produced by the run")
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
    _report(status, out)
    return 0


def _report(status: dict[str, Any], out: Path) -> None:
    """One screen of numbers: metrics, answer metrics, cache hits, seconds."""
    _say(f"eval ok in {status.get('eval_seconds')}s, snapshot -> {out / 'snapshot.json'}")
    _say(f"questions: {status.get('questions')}, namespace: {status.get('namespace')}")
    for key, value in (status.get("metrics") or {}).items():
        _say(f"  {key}: {value}")
    for key, value in (status.get("answer_metrics") or {}).items():
        _say(f"  answer.{key}: {value}")
    cache = status.get("cache") or {}
    if cache:
        _say(f"  embed cache: {cache}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
