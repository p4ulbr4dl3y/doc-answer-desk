"""Watch corpus-v2 OCR uploads and question every document the moment it is complete.

The OCR runner uploads `<doc>.jsonl` every few pages. A document is ready only when every
page 1..N is present with `finish_reason == "stop"`; then this loop chunks it, uploads the
chunks, and asks the `beam-free` questions through the project's f1 SOCKS tunnel.

One daemon per machine, append-only state in `~/.cache/ocrrag/qauto-state.json`:

    uv run python labs/corpus_v2_qauto.py --once
    uv run python labs/corpus_v2_qauto.py --interval 120
"""

from __future__ import annotations

import argparse
import datetime
import fcntl
import json
import os
import pathlib
import socket
import subprocess
import sys
import time
import urllib.request
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from corpus_v2_chunks import complete, manifest_of, rows_of  # noqa: E402
from corpus_v2_questions import pick  # noqa: E402

REPO = "p4ulbr4dl3y/ocrrag-plain-corpus-v2"
RUN = "uocr2-q4km-ru-v2-20261106"
PAGES_PREFIX = f"runs/{RUN}/ru-q4km/pages"
HOME = pathlib.Path.home()
CACHE = HOME / ".cache/ocrrag"
STATE = CACHE / "qauto-state.json"
LOCK = CACHE / "qauto.lock"
LOG = CACHE / "qauto.log"
DEFAULT_MANIFEST = pathlib.Path("data/corpus-v2/manifest.jsonl")
DEFAULT_CHUNKS = pathlib.Path("data/corpus-v2/chunks")
DEFAULT_QUESTIONS = pathlib.Path("data/corpus-v2/questions")
DEFAULT_PAGES = pathlib.Path("/tmp/v2pages")
PER_DOC = 30


def now() -> str:
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


def log(message: str) -> None:
    line = f"{now()} {message}"
    print(line, flush=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as sink:
        sink.write(line + "\n")


def bearer(path: pathlib.Path) -> str:
    if path.exists():
        return path.read_text().strip()
    return os.environ.get("HF_TOKEN", "")


def api(path: str, token: str) -> list[dict[str, Any]]:
    request = urllib.request.Request(
        f"https://huggingface.co/api/datasets/{REPO}/tree/main/{path}",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())


def download(path: str, dest: pathlib.Path, token: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    request = urllib.request.Request(
        f"https://huggingface.co/datasets/{REPO}/resolve/main/{path}",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(request, timeout=180) as response, tmp.open("wb") as sink:
        while True:
            block = response.read(1 << 20)
            if not block:
                break
            sink.write(block)
    tmp.replace(dest)


def upload(path: pathlib.Path, remote: str, token: str) -> None:
    env = dict(os.environ, HF_TOKEN=token)
    result = subprocess.run(
        [
            "hf",
            "upload",
            REPO,
            str(path),
            remote,
            "--repo-type",
            "dataset",
            "--commit-message",
            f"corpus-v2: {path.stem}",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=300,
    )
    if result.returncode:
        raise RuntimeError(f"hf upload failed: {result.stderr[-400:]}")


def load_state() -> dict[str, Any]:
    if not STATE.exists():
        return {"docs": {}}
    return json.loads(STATE.read_text())


def save_state(state: dict[str, Any]) -> None:
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True))
    tmp.replace(STATE)


def questions_done(path: pathlib.Path, expected: int = PER_DOC) -> bool:
    if not path.exists():
        return False
    accepted = 0
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        if json.loads(line).get("accepted"):
            accepted += 1
    # One question can be unsalvageable (the model keeps asking for a page number).
    # A large document may still ship with 29/30 rather than stall the whole cohort.
    return accepted >= expected or (expected >= 10 and accepted >= expected - 1)


def prune_rejected(path: pathlib.Path) -> int:
    if not path.exists():
        return 0
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    keep = [row for row in rows if row.get("accepted")]
    if len(keep) == len(rows):
        return 0
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in keep))
    return len(rows) - len(keep)


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            return True
    except OSError:
        return False


def ensure_tunnel() -> bool:
    if port_open(10808):
        return True
    log("tunnel :10808 down; starting exa-tunnel")
    result = subprocess.run(["ssh", "-f", "-N", "exa-tunnel"], capture_output=True, text=True)
    if result.returncode:
        log(f"tunnel failed: {result.stderr[-300:]}")
        return False
    for _ in range(20):
        time.sleep(1)
        if port_open(10808):
            log("tunnel up")
            return True
    log("tunnel did not open :10808")
    return False


def run_questions(
    doc_id: str,
    *,
    chunks: pathlib.Path,
    questions: pathlib.Path,
    key_file: pathlib.Path,
    prompts_file: pathlib.Path,
    timeout: float,
) -> bool:
    python = sys.executable
    script = pathlib.Path(__file__).with_name("corpus_v2_questions.py")
    command = [
        python,
        str(script),
        "--docs",
        doc_id,
        "--chunks-dir",
        str(chunks),
        "--out-dir",
        str(questions),
        "--key-file",
        str(key_file),
        "--prompts-file",
        str(prompts_file),
        "--proxy",
        "127.0.0.1:10808",
        "--retry-rejected",
        "--per-doc",
        str(PER_DOC),
        "--concurrency",
        "4",
        "--upload-every",
        "10",
        "--timeout",
        str(timeout),
    ]
    log(f"questions {doc_id}: start")
    result = subprocess.run(command, capture_output=True, text=True, timeout=3600)
    tail = (result.stdout or "").strip().splitlines()[-4:]
    for line in tail:
        log(f"questions {doc_id}: {line}")
    if result.returncode:
        log(f"questions {doc_id}: FAILED rc={result.returncode} {result.stderr[-500:]}")
        return False
    log(f"questions {doc_id}: done")
    return True


def build_chunks(
    doc_id: str,
    *,
    pages: pathlib.Path,
    chunks: pathlib.Path,
    run_id: str,
) -> bool:
    python = sys.executable
    script = pathlib.Path(__file__).with_name("corpus_v2_chunks.py")
    command = [
        python,
        str(script),
        "--doc",
        doc_id,
        "--pages-dir",
        str(pages),
        "--out",
        str(chunks),
        "--run-id",
        run_id,
    ]
    log(f"chunks {doc_id}: start")
    result = subprocess.run(command, capture_output=True, text=True, timeout=900)
    for line in (result.stdout or "").strip().splitlines()[-3:]:
        log(f"chunks {doc_id}: {line}")
    if result.returncode:
        log(f"chunks {doc_id}: FAILED rc={result.returncode} {result.stderr[-500:]}")
        return False
    return True


def upload_chunks(doc_id: str, chunks: pathlib.Path, token: str) -> None:
    path = chunks / f"{doc_id}.jsonl"
    if not path.exists():
        raise RuntimeError(f"chunks file missing: {path}")
    upload(path, f"chunks-v2/{path.name}", token)
    manifest = chunks / "manifest.jsonl"
    if manifest.exists():
        upload(manifest, "chunks-v2/manifest.jsonl", token)


def process(
    doc_id: str,
    *,
    pages: pathlib.Path,
    chunks: pathlib.Path,
    questions: pathlib.Path,
    manifests: dict[str, dict[str, Any]],
    token: str,
    key_file: pathlib.Path,
    prompts_file: pathlib.Path,
    timeout: float,
) -> bool:
    local_pages = pages / f"{doc_id}.jsonl"
    if not local_pages.exists():
        log(f"{doc_id}: no local pages")
        return False
    rows = rows_of(local_pages)
    ready, why = complete(manifests[doc_id], rows)
    if not ready:
        log(f"{doc_id}: not complete ({why})")
        return False
    log(f"{doc_id}: complete ({len(rows)} pages), chunking")
    if not build_chunks(doc_id, pages=pages, chunks=chunks, run_id=RUN):
        return False
    upload_chunks(doc_id, chunks, token)
    log(f"{doc_id}: chunks uploaded")
    expected = min(PER_DOC, len(pick(rows_of(chunks / f"{doc_id}.jsonl"), PER_DOC)))
    if questions_done(questions / f"{doc_id}.jsonl", expected):
        log(f"{doc_id}: questions already complete")
        return True
    ok = run_questions(
        doc_id,
        chunks=chunks,
        questions=questions,
        key_file=key_file,
        prompts_file=prompts_file,
        timeout=timeout,
    )
    dropped = prune_rejected(questions / f"{doc_id}.jsonl")
    if dropped:
        log(f"{doc_id}: dropped {dropped} rejected question(s)")
        upload(questions / f"{doc_id}.jsonl", f"questions-v2/{doc_id}.jsonl", token)
    if ok and not questions_done(questions / f"{doc_id}.jsonl", expected):
        log(f"{doc_id}: incomplete questions, retry next scan")
        return False
    return ok


def scan(args: argparse.Namespace) -> bool:
    token = bearer(args.token_file)
    if not token:
        raise SystemExit("no HF token: --token-file or HF_TOKEN")
    manifests = manifest_of(args.manifest)
    CACHE.mkdir(parents=True, exist_ok=True)
    state = load_state()
    docs = state.setdefault("docs", {})
    remote = api(PAGES_PREFIX, token)
    work = False
    for item in remote:
        if not item.get("path", "").endswith(".jsonl"):
            continue
        doc_id = pathlib.PurePosixPath(item["path"]).stem
        if doc_id not in manifests:
            log(f"{doc_id}: not in manifest, skip")
            continue
        prior = docs.get(doc_id, {})
        if prior.get("oid") == item.get("oid") and prior.get("questions"):
            continue
        if questions_done(args.questions / f"{doc_id}.jsonl"):
            docs.setdefault(doc_id, {})["questions"] = True
            docs[doc_id]["oid"] = item.get("oid")
            save_state(state)
            continue
        local_pages = args.pages_dir / f"{doc_id}.jsonl"
        if prior.get("oid") != item.get("oid") or not local_pages.exists():
            log(f"{doc_id}: download {item.get('size')} B")
            download(item["path"], local_pages, token)
            docs.setdefault(doc_id, {})["oid"] = item.get("oid")
            save_state(state)
        if not ensure_tunnel():
            log("skip questions until the tunnel is back")
            break
        work = True
        try:
            ok = process(
                doc_id,
                pages=args.pages_dir,
                chunks=args.chunks_dir,
                questions=args.questions,
                manifests=manifests,
                token=token,
                key_file=args.key_file,
                prompts_file=args.prompts_file,
                timeout=args.timeout,
            )
        except Exception as exc:  # the daemon must survive one bad document
            log(f"{doc_id}: EXCEPTION {type(exc).__name__}: {exc}")
            ok = False
        if ok:
            docs.setdefault(doc_id, {})["questions"] = True
            save_state(state)
    if not remote:
        log("no OCR page files yet")
    return work


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="corpus_v2_qauto", description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=pathlib.Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--pages-dir", type=pathlib.Path, default=DEFAULT_PAGES)
    parser.add_argument("--chunks-dir", type=pathlib.Path, default=DEFAULT_CHUNKS)
    parser.add_argument("--questions", type=pathlib.Path, default=DEFAULT_QUESTIONS)
    parser.add_argument(
        "--token-file", type=pathlib.Path, default=pathlib.Path("/content/.hf_token")
    )
    parser.add_argument("--key-file", type=pathlib.Path, default=CACHE / "oc_key")
    parser.add_argument("--prompts-file", type=pathlib.Path, default=CACHE / "prompts-v1.json")
    parser.add_argument("--interval", type=int, default=120)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)

    CACHE.mkdir(parents=True, exist_ok=True)
    lock = LOCK.open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("another qauto is running") from None
    log(f"start pid={os.getpid()} interval={args.interval}s")
    while True:
        try:
            scan(args)
        except Exception as exc:
            log(f"scan failed: {type(exc).__name__}: {exc}")
        if args.once:
            break
        time.sleep(args.interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
