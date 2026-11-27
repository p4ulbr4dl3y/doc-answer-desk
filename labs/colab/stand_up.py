"""The stand on a rented GPU: three GGUF models, one server each, no corpus needed.

The eval client can live anywhere as long as it can reach two things: a model endpoint and the
environment server that owns the corpus. This script brings up the first half on a Colab VM -
the models - so the local machine is free for whatever else is being trained on it.

    colabx -a default up --gpu T4
    colabx env --llamacpp                    # prebuilt CUDA binary, never build from source
    HF_TOKEN=... colabx exec labs/colab/stand_up.py --timeout 1800

What it does, in order: downloads the three Q4_K_M files from the transfer repo (1.1 GiB each,
cached in `/content/.colabx/models`), starts `llama-server` for each on 8081/8082/8083, waits for
`/health`, and prints the VRAM ladder plus one throughput measurement at the deployed context.

Two things this script deliberately does not do: it does not quantize the KV cache (on T4 that
costs six times the generation speed) and it does not start the environment server, because that
one needs the corpus and therefore a decision about where the corpus lives.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, "/content/.colabx")

from prelude import bench, hf, llamacpp, vram, warmup

REPO = "p4ulbr4dl3y/ocrrag-deep-stand"
MODELS = {
    "base": "gguf/LFM3-1.7B-Q4_K_M.gguf",
    "v11": "gguf/LFM3-1.7B-v11-Q4_K_M.gguf",
    "v2": "gguf/LFM3-1.7B-v2-Q4_K_M.gguf",
}
PORTS = {"v2": 8081, "v11": 8082, "base": 8083}
# The deployed context: `max_steps` in the agent and a 36864 window are what the stand measured
# against. Does not have to fit in the KV cache for every model at once - 16 GiB holds three.
CONTEXT = 36864


def health(port: int, timeout_s: float = 240.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as reply:
                return json.load(reply)
        except Exception:
            time.sleep(2)
    raise SystemExit(f"порт {port}: сервер не ответил за {timeout_s:.0f} с")


def main() -> int:
    if not os.environ.get("HF_TOKEN"):
        print("нет HF_TOKEN: репозиторий приватный", file=sys.stderr)
        return 2
    paths = {name: hf(f"{REPO}/{remote}") for name, remote in MODELS.items()}
    for name, path in paths.items():
        print(f"модель {name}: {path} ({pathlib.Path(path).stat().st_size / 2**30:.2f} ГиБ)")

    info = llamacpp()
    print("llama.cpp:", info["bindir"])
    # PTX JIT pays once per VM and looks like a hang on the first token; do it before timing.
    print("прогрев:", warmup(info["cli"], paths["v2"]))
    print("VRAM до серверов:", vram())

    servers: list[subprocess.Popen] = []
    for name, port in PORTS.items():
        log = open(f"/content/stand-{name}.log", "w")  # noqa: SIM115 - lives as long as the vm
        process = subprocess.Popen(
            [
                info["server"],
                "-m",
                paths[name],
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--jinja",
                "-c",
                str(CONTEXT),
                "-ngl",
                "99",
                "--no-webui",
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        servers.append(process)
        print(f"{name}: pid {process.pid} на порту {port}")
    for name, port in PORTS.items():
        print(f"{name} health:", health(port), flush=True)
    print("VRAM после серверов:", vram())

    for name, path in paths.items():
        result = bench(info["cli"], path, ngl=99, fa="on", n=128, ctx=CONTEXT)
        print(f"замер {name} ctx={CONTEXT}:", result, flush=True)
    print("серверы живы, eval-клиент может идти на 8081/8082/8083")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
