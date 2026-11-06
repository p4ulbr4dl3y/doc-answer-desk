"""GRPO pilot in one Kaggle kernel: stand up, train, push the adapter back.

    python deep_pilot.py            # inside the kernel, after kagglex pushed it

Kaggle has no live shell: a run is a batch session that starts from an empty
container and ends when the script ends. So everything the Colab flow did in
separate `colabx sh` calls is one script here, and the only thing that carries
state out of the box is `/kaggle/working` - which is why the adapter is pushed
to the hub *before* the script exits.

Why the stand lives in the same box: the reward must come from the deployed
environment (same spec keys, same llama.cpp builds, same pgvector index), and a
GRPO step pays for every tool call a completion makes. A pilot that reaches the
stand over the internet spends minutes per step on latency and loses a step
every time the tunnel blinks.

Two cards, two jobs: the embedder and the reranker sit on card 0 (~2 GiB), the
trainer gets card 1 alone. That is the whole reason this port is worth it.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

REPO = os.environ.get("REPO", "p4ulbr4dl3y/ocrrag-deep-env")
ADAPTER_REPO = os.environ.get("ADAPTER_REPO", "p4ulbr4dl3y/ocrrag-lfm3-deep-lora-v2")
PILOT_REPO = os.environ.get("PILOT_REPO", "p4ulbr4dl3y/ocrrag-lfm3-deep-grpo-pilot")
LLAMA_TAG = os.environ.get("LLAMA_TAG", "b11925")

STEPS = int(os.environ.get("STEPS", "12"))
ROWS = int(os.environ.get("ROWS", "1"))
GENERATIONS = int(os.environ.get("GENERATIONS", "8"))
MAX_NEW = int(os.environ.get("MAX_NEW", "256"))
# 4096 tokens x 8 generations asks for a 5 GiB attention buffer on a T4 and dies at step 0.
MAX_PROMPT = int(os.environ.get("MAX_PROMPT", "2048"))
LR = os.environ.get("LR", "1e-6")
ADAPTER_STEP = int(os.environ.get("ADAPTER_STEP", "150"))
# `CLEAN=1` trains on the released model itself: the pilot then measures the reward on
# behaviour nobody installed, which is the only way to tell "the reward cannot separate the
# base model's own answers" from "SFT taught nothing the reward can see".
CLEAN = os.environ.get("CLEAN", "") not in ("", "0")
TRAIN_CARD = os.environ.get("TRAIN_CARD", "1")
STAND_CARD = os.environ.get("STAND_CARD", "0")
PORT = int(os.environ.get("PORT", "9101"))
# `UNTIL=search` stops the run after the stand answers: a cheap gate before spending a pilot on
# a box whose postgres or llama.cpp may still be wrong.
UNTIL = os.environ.get("UNTIL", "all")
# `SKIP=postgres,packages` re-runs a single suspicious stage instead of the ten minutes in front
# of it: the CUDA question costs four minutes this way and forty otherwise.
SKIP = {s.strip() for s in os.environ.get("SKIP", "").split(",") if s.strip()}

WORK = Path("/kaggle/working")
ENV = WORK / "env"
REPO_DIR = WORK / "repo"
RUNS = WORK / "runs"
LOGS = WORK / "logs"
PORT_DSN_RE = "55432"

LLAMA_BASE = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_TAG}/"
DEVICE_INFO: dict = {}


# ------------------------------------------------------------------ plumbing


def sh(
    cmd: str,
    *,
    timeout: int = 3600,
    env: dict | None = None,
    check: bool = True,
    quiet: bool = False,
) -> str:
    """Run a shell command as a detached child and wait for its rc file.

    Twice now the kernel died with no traceback and no final line - the stream simply stopped,
    which named nothing. A detached child writes its own log and exit code into `/kaggle/working`,
    which is collected even for an errored kernel, so the next death will say which command it
    was and how far it got. The heartbeat is for the same reason: it proves the parent is alive.
    """
    merged = dict(os.environ)
    merged.update(env or {})
    tag = hashlib.md5(f"{cmd}|{len(cmd)}".encode()).hexdigest()[:10]
    log = LOGS / (f"cmd-{tag}.log")
    rc_file = LOGS / (f"cmd-{tag}.rc")
    for stale in (log, rc_file):
        if stale.exists():
            stale.unlink()
    if not quiet:
        print("    -> {}".format(cmd.split("\n")[0][:110]), flush=True)
    script = f"cd {WORK}; ( {cmd} ) > {log} 2>&1; echo $? > {rc_file}"
    started = time.time()
    subprocess.Popen(
        ["setsid", "bash", "-c", script],
        env=merged,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    wait_until = started + timeout
    tick = 0
    while not rc_file.exists():
        if time.time() > wait_until:
            raise SystemExit(
                "команда не уложилась в {}s: {}\n{}".format(
                    timeout, cmd.split("\n")[0][:200], _tail(log)
                )
            )
        time.sleep(0.2)
        tick += 1
        if not quiet and tick % 150 == 0:
            print(f"    . {int(time.time() - started)}s {_tail(log, 1)[:120]}", flush=True)
    rc = int(rc_file.read_text().strip() or "-1")
    out = log.read_text(encoding="utf-8", errors="replace").strip() if log.exists() else ""
    if not quiet:
        tail = "\n".join(out.splitlines()[-4:])
        nested = ("\n      " + tail.replace("\n", "\n      ")) if tail else ""
        print(f"    done ({time.time() - started:.0f}s rc={rc}){nested}", flush=True)
    if check and rc != 0:
        raise SystemExit("stage failed: {}\n{}".format(cmd.split("\n")[0][:200], out[-2500:]))
    return out


def _tail(path: Path, lines: int = 6) -> str:
    if not path.exists():
        return ""
    return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])


def stage(name: str, **fields: object) -> float:
    print(f"STAGE {name} {json.dumps(fields, ensure_ascii=False)}", flush=True)
    return time.time()


def done(name: str, started: float, **fields: object) -> None:
    # `default=str`: a Path among the fields must not turn a finished stage into a TypeError on
    # the report line - the work is already done and only the print is left.
    print(
        "DONE {} {}".format(
            name,
            json.dumps(
                dict(fields, s=round(time.time() - started, 1)), ensure_ascii=False, default=str
            ),
        ),
        flush=True,
    )


def token() -> str:
    value = (os.environ.get("HF_TOKEN") or "").strip()
    if value:
        return value
    try:  # the clean way: an account secret, nothing in the notebook text
        from kaggle_secrets import UserSecretsClient

        value = (UserSecretsClient().get_secret("HF_TOKEN") or "").strip()
        if value:
            return value
    except Exception:
        pass
    value = "__HF_TOKEN__"
    if not value.startswith("__"):
        print(
            "    token в тексте ядра: заведите Kaggle secret HF_TOKEN и перестаньте так делать",
            flush=True,
        )
        return value
    raise SystemExit("нет HF_TOKEN: secret Kaggle HF_TOKEN или переменная окружения")


def skipped(stage_name: str) -> bool:
    if stage_name in SKIP:
        print(f"SKIP {stage_name}", flush=True)
        return True
    return False


def maybe_stop(stage_name: str) -> None:
    if UNTIL != "all" and stage_name == UNTIL:
        print(
            "RESULT " + json.dumps({"ok": True, "until": stage_name}, ensure_ascii=False),
            flush=True,
        )
        raise SystemExit(0)


def download(patterns: list[str], dest: Path) -> None:
    from huggingface_hub import snapshot_download

    dest.mkdir(parents=True, exist_ok=True)
    snapshot_download(
        REPO, repo_type="dataset", local_dir=str(dest), allow_patterns=patterns, token=token()
    )


# -------------------------------------------------------------------- stages


def main() -> int:
    for path in (ENV, REPO_DIR, RUNS, LOGS):
        path.mkdir(parents=True, exist_ok=True)

    t = stage(
        "params",
        steps=STEPS,
        rows=ROWS,
        generations=GENERATIONS,
        max_new=MAX_NEW,
        max_prompt=MAX_PROMPT,
        lr=LR,
        adapter_step=ADAPTER_STEP,
        train_card=TRAIN_CARD,
        stand_card=STAND_CARD,
    )
    token()
    done("params", t)

    t = stage("fetch")
    download(["code.tgz", "data/train.jsonl", "pg/*", "gguf/*"], ENV)
    sh(f"cd {REPO_DIR} && tar xzf {ENV}/code.tgz", timeout=600)
    # The embedder left the serving box as ten parts: one 520 MB PUT died there, ten 52 MB ones
    # landed. Reassembly is local, so it is a `cat` and a size.
    embedder = ENV / "gguf" / "giga-embeddings-480m-0826-q8_0.gguf"
    if not embedder.exists():
        sh(f"cd {ENV}/gguf && cat parts/emb-part-* > {embedder.name}", timeout=600)
    size = embedder.stat().st_size
    if size < 400 * 1024 * 1024:
        raise SystemExit(f"эмбеддер собран не полностью: {size} байт")
    files = sorted(p.name for p in (ENV / "pg").glob("*"))
    ggufs = sorted(p.name for p in (ENV / "gguf").glob("*.gguf"))
    done("fetch", t, pg=files, ggufs=ggufs, embedder_mb=round(size / 1024 / 1024))

    t = stage("postgres")
    if not skipped("postgres"):
        postgres()
    done("postgres", t)
    maybe_stop("postgres")

    t = stage("packages")
    # Plugins are found by entry point, so the packages must be installed, not merely on the
    # path; `--no-deps` because the image already carries the heavy ones. The OCR plugins then
    # come off: the registry loads every registered plugin, and one of them drags paddle and
    # tensorflow in for nothing.
    sh(
        f"cd {REPO_DIR} && for p in packages/*/; do "
        'pip install -q --no-deps -e "$p" || echo "   fail $p"; done && '
        "pip uninstall -y -q ocrrag-plugin-ocr-unlimited ocrrag-plugin-ocr-paddle "
        "ocrrag-plugin-contextualizer-llm ocrrag-plugin-connector-files >/dev/null 2>&1; "
        "pip install -q pypdfium2 httpx pydantic-settings 'psycopg[binary]' psycopg-pool "
        "huggingface_hub",
        timeout=1800,
    )
    plugins = sh(
        'python -c "from importlib.metadata import entry_points as e; '
        "print([x.name for x in e(group='ocrrag.answerer')])\"",
        quiet=True,
    )
    if "agent" not in plugins:
        # An empty list here means the editable install pointed at a directory that is not the
        # repository: the registry then starts with no plugins and the first real call dies.
        raise SystemExit(f"плагины не встали: {plugins[-300:]!r}")
    # trl is pinned: the GRPO trainer's arguments are the version's arguments. torchao 0.10.0
    # ships with the image and breaks peft's import, so it comes off.
    sh(
        "pip install -q 'trl==1.17.1' 'transformers>=4.57' peft accelerate; "
        "pip uninstall -y -q torchao || true",
        timeout=1800,
    )
    done("packages", t, answerers=plugins[-200:])
    maybe_stop("packages")

    t = stage("llama")
    binary, libs = llama() if not skipped("llama") else ("", "")
    done("llama", t, binary=binary, **DEVICE_INFO)
    maybe_stop("llama")

    t = stage("stand")
    if skipped("stand"):
        return 0
    env_token = start_stand(binary, libs)
    health = wait_health(env_token)
    done("stand", t, health=health)

    t = stage("search")
    elapsed, answer = live_search(env_token)
    done("search", t, s=elapsed, answer=answer[:200])
    maybe_stop("search")

    adapter: Path | None = None
    if CLEAN:
        print("    CLEAN=1: тренер стартует с релизной модели, адаптер не тянется")
    else:
        t = stage("adapter")
        adapter = pull_adapter()
        done("adapter", t, path=str(adapter))
        maybe_stop("adapter")

    t = stage("grpo")
    summary = train(adapter, env_token)
    done("grpo", t, mean_reward=summary.get("mean_reward"))

    t = stage("push")
    pushed = push_pilot(summary)
    done("push", t, repo=pushed)
    maybe_stop("push")

    print(
        "RESULT "
        + json.dumps(
            {
                "ok": True,
                "steps": STEPS,
                "rows": ROWS,
                "generations": GENERATIONS,
                "trainer": summary,
                "pilot_repo": pushed,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 0


def _ld_path(*dirs: str) -> str:
    """The loader path for llama.cpp: the driver stub first, then the caller's directories.

    `libcuda.so.1` lives in `/usr/local/nvidia/lib64` in this image and reaches the loader only
    through the inherited `LD_LIBRARY_PATH` (or the ld cache). Overwriting that variable with
    just the tarball directories made the CUDA backend load silently fail and print `(none)`.
    """
    parts = ["/usr/local/nvidia/lib64"]
    parts.extend(d for d in dirs if d)
    inherited = os.environ.get("LD_LIBRARY_PATH", "")
    if inherited:
        parts.append(inherited)
    return ":".join(parts)


def cuda12_libs() -> str:
    """The CUDA 12 runtime and cuBLAS, from pip.

    The image ships CUDA 13.0 with cuBLAS 13.1 and a 580 driver. The 13.4 llama.cpp build needs
    a 13.4 driver (`the provided PTX was compiled with an unsupported toolchain` on the first
    real kernel), and the 12.8 build needs `libcublas.so.12`, which the image does not carry at
    all. So the pair comes from pip: the wheels are a matched 12.x set, and 580 is far newer
    than CUDA 12.8 requires.
    """
    sh("pip install -q nvidia-cublas-cu12 nvidia-cuda-runtime-cu12", timeout=1800)
    # `nvidia.cublas.lib.__file__` is None: the wheels ship namespace packages without `__init__`,
    # so the directories are found by the libraries themselves, not by module attributes.
    out = sh(
        'python -c "import glob, os, site; '
        "roots = site.getsitepackages() + [site.getusersitepackages()]; "
        "hits = {os.path.dirname(p) for root in roots "
        "for lib in ('libcudart.so*', 'libcublas.so*') "
        "for p in glob.glob(os.path.join(root, 'nvidia', '*', 'lib', lib))}; "
        'print(chr(10).join(sorted(hits)))"',
        quiet=True,
    )
    dirs = [line.strip() for line in out.splitlines() if line.strip().endswith("/lib")]
    if len(dirs) < 2:
        raise SystemExit(f"не нашлись библиотеки CUDA 12 из pip: {out[-400:]!r}")
    return ":".join(dirs)


def llama() -> tuple[str, str]:
    """A llama.cpp build whose CUDA backend both registers and runs.

    `--list-devices` is not enough: a device query answers happily while every kernel launch
    fails, which is exactly how the 13.4 build behaved. The check below also computes a tiny
    matmul through the backend, so "CUDA ok" means a kernel really ran.
    """
    pip_libs = cuda12_libs()
    for tag in ("12.8",):
        name = f"llama-{LLAMA_TAG}-bin-ubuntu-cuda-{tag}-x64.tar.gz"
        out = sh(
            "cd /tmp && rm -rf llama-b* cudart-* && "
            f"curl -sSL -o llama.tgz '{LLAMA_BASE}{name}' && tar xzf llama.tgz && "
            "ls -d llama-b*/ 2>/dev/null",
            timeout=900,
            check=False,
        )
        if not out.strip():
            print(f"    {tag}: нет сборки", flush=True)
            continue
        llama_dir = sh("ls -d /tmp/llama-b*/ | head -1", quiet=True).strip().rstrip("/")
        binary = sh("ls /tmp/llama-b*/llama-server | head -1", quiet=True).strip()
        libs = _ld_path(pip_libs, llama_dir)
        devices = sh(
            f"LD_LIBRARY_PATH={libs} {binary} --list-devices 2>&1 | head -12",
            timeout=300,
            check=False,
        )
        driver = "?"
        if os.path.exists("/proc/driver/nvidia/version"):
            with open("/proc/driver/nvidia/version") as handle:
                driver = handle.read().split("Kernel Module for x86_64")[-1].strip()[:40]
        if "CUDA" not in devices.upper():
            llama_so = f"{llama_dir}/libggml-cuda.so"
            reason = sh(
                f'LD_LIBRARY_PATH={libs} python3 -c "import ctypes; '
                f"ctypes.CDLL('{llama_so}', mode=ctypes.RTLD_GLOBAL)\" 2>&1 | tail -2",
                check=False,
                quiet=True,
            )
            dev_tail = devices.strip()[:400]
            why = reason.strip()[:400]
            print(f"    {tag}: без CUDA, драйвер {driver}\n{dev_tail}\n{why}", flush=True)
            continue
        # A real launch, with the smallest model in the box: 2 048 tokens is a second of work
        # and it is the difference between a registered backend and a working one.
        # A separate script, because `pkill -f 'llama-server.*8299'` also matches the shell whose
        # command line carries the same words - it kills the wrapper and the exit code never lands.
        smoke = sh(
            f"cat > {WORK}/smoke.sh <<'EOF'\n"
            "#!/bin/bash\n"
            f"export LD_LIBRARY_PATH={libs}\n"
            f"export CUDA_VISIBLE_DEVICES={STAND_CARD}\n"
            f"cd {WORK}\n"
            f"nohup {binary} -m env/gguf/edge150m-Q8_0.gguf --rerank --pooling rank -ngl 99 "
            "-c 2048 -b 512 -ub 512 -np 1 --port 8299 --host 127.0.0.1 >logs/smoke.log 2>&1 &\n"
            "pid=$!\n"
            "code=000\n"
            "for i in $(seq 1 120); do\n"
            "  code=$(curl -s -m 5 -o /dev/null -w '%{http_code}' http://127.0.0.1:8299/health)\n"
            '  [ "$code" = "200" ] && break\n'
            "  kill -0 $pid 2>/dev/null || break\n"
            "  sleep 2\n"
            "done\n"
            "kill $pid 2>/dev/null\n"
            "echo code=$code\n"
            "EOF\n"
            f"bash {WORK}/smoke.sh",
            timeout=180,
            check=False,
        )
        if "code=200" not in smoke:
            print(
                "    {}: бэкенд зарегистрирован, но модель не поднялась\n{}".format(
                    tag, tail_log("smoke.log", 12)
                ),
                flush=True,
            )
            continue
        print(f"    {tag}: CUDA ok, драйвер {driver}", flush=True)
        DEVICE_INFO.update({"driver": driver, "tag": tag})
        return binary, libs
    raise SystemExit("ни одна сборка llama.cpp не заработала на CUDA")


def postgres() -> None:
    # `--no-install-recommends` halves the download and the number of postinst scripts; the
    # frontend is passed through the environment so it applies to every apt call, not just one.
    apt_env = {"DEBIAN_FRONTEND": "noninteractive"}
    sh("apt-get -qq update", timeout=900, env=apt_env)
    sh(
        "apt-get -qq install -y --no-install-recommends postgresql postgresql-server-dev-all "
        "build-essential",
        timeout=1800,
        env=apt_env,
    )
    sh(
        "[ -d /tmp/pgvector ] || git clone -q --depth 1 --branch v0.8.0 "
        "https://github.com/pgvector/pgvector.git /tmp/pgvector",
        timeout=600,
    )
    sh("cd /tmp/pgvector && make -s >/dev/null 2>&1 && make install >/dev/null 2>&1", timeout=900)
    # The store's `dsn` is part of the index fingerprint and the namespace must match the
    # deployed one byte for byte, so postgres moves to the port the plugin expects (55432).
    sh("sed -i 's/^port = 5432/port = 55432/' /etc/postgresql/*/main/postgresql.conf", timeout=120)
    sh(
        "(service postgresql start >/dev/null 2>&1 || "
        "pg_ctlcluster $(ls /usr/lib/postgresql | head -1) main start) "
        "&& sleep 3 && su postgres -c \"psql -tAc 'select 1'\"",
        timeout=600,
    )
    sh(
        'su postgres -c "psql -tAc \\"select 1 from pg_roles where rolname=\'ocrrag\'\\""'
        "| grep -q 1 || "
        'su postgres -c "psql -qc \\"create role ocrrag login password \'ocrrag\' superuser\\""',
        timeout=300,
    )
    sh(
        'su postgres -c "psql -tAc \\"select 1 from pg_database where datname=\'ocrrag\'\\""'
        "| grep -q 1 || "
        "su postgres -c 'createdb -O ocrrag ocrrag'",
        timeout=300,
    )
    sh(
        f"export PGPORT={PORT_DSN_RE} PGPASSWORD=ocrrag; "
        "psql -h 127.0.0.1 -U ocrrag -d ocrrag -q -c 'create extension if not exists vector'",
        timeout=300,
    )
    sh(
        f"export PGPORT={PORT_DSN_RE} PGPASSWORD=ocrrag; "
        f"grep -v '^\\\\' {ENV}/pg/eval_chunks.sql | psql -h 127.0.0.1 -U ocrrag -d ocrrag -q",
        timeout=1800,
    )
    sh(
        f"export PGPORT={PORT_DSN_RE} PGPASSWORD=ocrrag; "
        f"gzip -dc {ENV}/pg/eval_chunks.csv.gz | psql -h 127.0.0.1 -U ocrrag -d ocrrag -q "
        "-c '\\copy eval_chunks from stdin with (format csv)'",
        timeout=1800,
    )
    rows = (
        sh(
            f"export PGPORT={PORT_DSN_RE} PGPASSWORD=ocrrag; "
            "psql -h 127.0.0.1 -U ocrrag -d ocrrag -tAc 'select count(*) from eval_chunks'",
            quiet=True,
        )
        .strip()
        .splitlines()[-1]
        .strip()
    )
    if rows != "2397":
        raise SystemExit(f"в индексе не 2397 строк: {rows!r}")


def start_stand(binary: str, libs: str) -> str:
    spec = ENV / "spec" / "deep-box.yaml"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text(SPEC, encoding="utf-8")
    token_value = uuid.uuid4().hex
    token_file = ENV / "env.token"
    token_file.write_text(token_value, encoding="utf-8")

    # A rerun in the same container leaves bound ports behind, and llama.cpp then exits with
    # `address already in use` while the health check reads the *old* server's answer.
    # `-sTCP:LISTEN` matters: plain `lsof -ti:PORT` matches clients and kills the env server.
    sh(
        f"for port in 8098 8200 {PORT}; do pids=$(lsof -ti:$port -sTCP:LISTEN 2>/dev/null); "
        '[ -n "$pids" ] && kill $pids; done; sleep 1; true',
        check=False,
    )

    def serve(model: str, args: str, log_name: str, port: int) -> None:
        sh(
            f"cd {WORK} && CUDA_VISIBLE_DEVICES={STAND_CARD} LD_LIBRARY_PATH={libs} "
            f"setsid nohup {binary} -m env/gguf/{model} {args} "
            f">logs/{log_name} 2>&1 </dev/null & echo started",
            timeout=120,
        )
        # A server that aborts during model load leaves a bound-nothing port and a core dump,
        # and the health loop then spends minutes on a process that is already gone.
        # 503 is llama.cpp for "still loading": the first launch also JIT-compiles the shipped
        # PTX for sm_75, which took over 25 s on a T4. A short wait declares a healthy server dead.
        for _ in range(120):
            if _port_open(port):
                return
            if not sh(
                f"pgrep -f 'llama-server -m env/gguf/{model}'", check=False, quiet=True
            ).strip():
                raise SystemExit(f"llama-server :{port} умер:\n{tail_log(log_name)}")
            time.sleep(2)
        raise SystemExit(f"llama-server :{port} не открыл порт:\n{tail_log(log_name)}")

    serve(
        "giga-embeddings-480m-0826-q8_0.gguf",
        "--embeddings --pooling mean -ngl 99 -c 8192 -b 8192 -ub 8192 -np 1 "
        "--port 8098 --host 127.0.0.1",
        "embed.log",
        8098,
    )
    # `-ub 1024` fails on the first real search: the plugin sends eight documents of up to 2400
    # chars in one batch (~1900 tokens) and llama.cpp rejects it as larger than the physical batch.
    serve(
        "edge150m-Q8_0.gguf",
        "--rerank --pooling rank -ngl 99 -c 16384 -b 8192 -ub 3072 -np 1 "
        "--port 8200 --host 127.0.0.1",
        "rerank.log",
        8200,
    )

    sh(
        f"cd {REPO_DIR}/labs && PYTHONPATH=$(ls -d {REPO_DIR}/packages/*/src | tr '\\n' ':') "
        f"setsid nohup python deep_env_server.py --spec {spec} --token '{token_value}' "
        f"--host 127.0.0.1 --port {PORT} >{LOGS}/env.log 2>&1 </dev/null & echo started",
        timeout=120,
    )
    return token_value


def _port_open(port: int) -> bool:
    code = sh(
        f"curl -s -m 2 -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{port}/health",
        check=False,
        quiet=True,
    ).strip()
    return code == "200"


def wait_health(env_token: str, attempts: int = 60) -> dict:
    # The model servers first: when the embedder dies on a missing gguf, the env server still
    # answers /health and the failure surfaces as "поиск не вернул текст" - one stage too late.
    for port in (8098, 8200):
        for _ in range(attempts):
            code = sh(
                f"curl -s -m 2 -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{port}/health",
                check=False,
                quiet=True,
            ).strip()
            if code == "200":
                break
            time.sleep(2)
        else:
            log_name = "embed.log" if port == 8098 else "rerank.log"
            raise SystemExit(f"порт {port} не поднялся:\n{tail_log(log_name)}")
    for _ in range(attempts):
        out = sh(
            f"curl -s -m 5 -H 'Authorization: Bearer {env_token}' http://127.0.0.1:{PORT}/health",
            check=False,
            quiet=True,
        )
        try:
            data = json.loads(out)
        except ValueError:
            time.sleep(3)
            continue
        if data.get("ok"):
            return {
                k: data.get(k)
                for k in (
                    "ok",
                    "namespace",
                    "search_k",
                    "candidates",
                    "max_hit_chars",
                    "max_tool_result_chars",
                )
            }
        time.sleep(3)
    raise SystemExit("стенд не поднялся:\n{}".format(tail_log("env.log")))


def live_search(env_token: str) -> tuple[float, str]:
    started = time.time()
    out = sh(
        f"curl -s -m 300 -X POST http://127.0.0.1:{PORT}/tool_call "
        f"-H 'Authorization: Bearer {env_token}' "
        "-H 'Content-Type: application/json' "
        '-d \'{"queries": ["На какой срок предоставлена настоящая лицензия?"], '
        '"seen_ids": [], "anchor": ""}\'',
        timeout=400,
        check=False,
    )
    if '"text"' not in out:
        raise SystemExit(f"поиск не вернул текст:\n{out[-800:]}")
    return round(time.time() - started, 1), out[:400]


def pull_adapter() -> Path:
    from huggingface_hub import HfApi, snapshot_download

    names = HfApi().list_repo_files(ADAPTER_REPO, repo_type="model", token=token())
    steps = sorted(
        {int(n.split("-")[1].split("/")[0]) for n in names if n.startswith("checkpoint-")}
    )
    if not steps:
        raise SystemExit(f"на хабе нет чекпойнтов: {ADAPTER_REPO}")
    step = ADAPTER_STEP if ADAPTER_STEP in steps else steps[-1]
    dest = WORK / "adapter"
    snapshot_download(
        ADAPTER_REPO,
        local_dir=str(dest),
        allow_patterns=[f"checkpoint-{step}/*"],
        token=token(),
    )
    return dest / f"checkpoint-{step}"


def train(adapter: Path | None, env_token: str) -> dict:
    log = LOGS / "train.log"
    save_steps = STEPS if STEPS > 0 else 25
    # An empty string is not "no adapter" to argparse: `--adapter --data ...` reads the next
    # flag as the value and the trainer dies before the first step.
    adapter_arg = f"--adapter {adapter} " if adapter else ""
    cmd = (
        f"cd {REPO_DIR}/labs && CUDA_VISIBLE_DEVICES={TRAIN_CARD} "
        "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True "
        f"PYTHONPATH={REPO_DIR}/packages/core/src:{REPO_DIR}/packages/lib-answer/src "
        "python deep_grpo_train.py --model LiquidAI/LFM3-1.7B "
        f"{adapter_arg}--data {ENV}/data/train.jsonl --out {RUNS}/grpo-pilot "
        f"--steps {STEPS} --rows {ROWS} --generations {GENERATIONS} --max-new {MAX_NEW} "
        f"--lr {LR} --max-prompt-tokens {MAX_PROMPT} "
        f"--url http://127.0.0.1:{PORT} --token-file {ENV}/env.token --save-steps {save_steps}"
    )
    proc = subprocess.Popen(
        cmd,
        shell=True,
        executable="/bin/bash",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    lines: list[str] = []
    assert proc.stdout is not None
    with open(log, "w", encoding="utf-8") as fh:
        for line in proc.stdout:
            fh.write(line)
            lines.append(line.rstrip("\n"))
            if line.startswith("{") or "{'loss'" in line:
                print("    " + line.rstrip("\n")[:300], flush=True)
    rc = proc.wait()
    if rc != 0:
        tail = "\n".join(lines[-25:])
        raise SystemExit(f"тренер упал ({rc}), хвост:\n{tail}")
    for line in reversed(lines):
        if line.startswith('{"kinds"'):
            return json.loads(line)
    raise SystemExit("тренер не напечатал сводку")


def push_pilot(summary: dict) -> str:
    """The adapter is the only thing that survives the container: push before exiting."""
    from huggingface_hub import HfApi

    out = RUNS / "grpo-pilot"
    if not out.exists():
        raise SystemExit(f"тренер не оставил {out}")
    api = HfApi(token=token())
    api.create_repo(PILOT_REPO, repo_type="model", private=True, exist_ok=True)
    path = f"steps-{STEPS}"
    api.upload_folder(
        folder_path=str(out),
        repo_id=PILOT_REPO,
        path_in_repo=path,
        commit_message=f"grpo pilot {STEPS} steps, rows={ROWS} gens={GENERATIONS}",
    )
    (out.parent / "pilot-summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return f"{PILOT_REPO}/{path}"


def tail_log(name: str, lines: int = 15) -> str:
    path = LOGS / name
    if not path.exists():
        return f"(нет {path})"
    return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])


SPEC = """\
version: "2"
corpus: distill-ocr
corpus_version: uocr2-q4km-ru-20261028

options:
  budget: {deadline_s: 7200, stage_deadline_s: 7200, escalation_s: 1800}
  chunk: {max_tokens: 800, overlap: 120, min_tokens: 24}
  embed: {batch: 16}
  retrieve: {k: 40, mode: dense}
  rerank: {top_n: 40}
  answer:
    max_citations: 5
    prompt: cite_v1
    auto_citations: false
    context: {max_per_document: 3, reorder: true}

stages:
  - port: ocr
    plugin: replay
    config: {require_stop: false, skip_broken: true, strict_parse: false}
  - {port: chunker, plugin: layout, config: {tokenizer_path: ""}}
  - port: embedder
    plugin: giga
    config: {base_url: "http://127.0.0.1:8098", dim: 1024, timeout_s: 600}
  - port: store
    plugin: pgvector
    config: {dim: 1024, table: eval_chunks}
  - port: reranker
    plugin: llamacpp
    config: {base_url: "http://127.0.0.1:8200", model: ru-reranker-edge-150m, batch: 8,
             timeout_s: 900}
  - port: answerer
    plugin: plain
    escalate_to: deep
    config: {base_url: "http://127.0.0.1:8082", model: "LFM3-1.7B", max_tokens: 400, max_hits: 8,
             max_hit_chars: 3200, max_context_chars: 12000, max_history_tokens: 1500}
  - port: answerer
    id: deep
    plugin: agent
    config:
      base_url: "http://127.0.0.1:9"
      model: "unused"
      api_key: "unused"
      max_steps: 4
      max_tool_calls: 6
      search_k: 6
      max_tool_result_chars: 16000
      max_hit_chars: 2400
      search_candidates: 40
"""


if __name__ == "__main__":
    sys.exit(main())
