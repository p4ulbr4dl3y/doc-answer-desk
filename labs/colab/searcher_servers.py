"""Embedder and reranker for the searcher collection, on one T4.

Both are the models the serving box runs, with the same flags the stand needs: `-ub 8192`
for the embedder (a table chunk is ~2151 tokens and `-ub 2048` is a 500), `-ub 3072` for the
reranker (eight hits of 2400 chars do not fit a smaller physical batch). The collector talks
to localhost, so there is no tunnel and no NAT in the call path.

    python /content/searcher_servers.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, "/content/.colabx")
from prelude import llamacpp  # noqa: E402

MODELS = "/content/artefacts/gguf"
EMBEDDER = f"{MODELS}/giga-embeddings-480m-0826-q8_0.gguf"
RERANKER = f"{MODELS}/edge150m-Q8_0.gguf"


def wait(port: int, seconds: int = 300) -> None:
    url = f"http://127.0.0.1:{port}/health"
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    print(f":{port} ok", flush=True)
                    return
        except Exception:
            pass
        time.sleep(2)
    raise SystemExit(f":{port} did not become healthy")


def main() -> int:
    ll = llamacpp()
    print({"server": ll["server"], "cudart": ll.get("cudart")}, flush=True)
    env = dict(os.environ)
    cudart = ll.get("cudart")
    if cudart:
        env["LD_LIBRARY_PATH"] = f"{cudart}:{env.get('LD_LIBRARY_PATH', '')}"
    for port in (8098, 8090):
        subprocess.run(
            [
                "bash",
                "-c",
                f"pids=$(lsof -ti:{port} -sTCP:LISTEN 2>/dev/null); "
                f'[ -n "$pids" ] && kill $pids || true',
            ],
            check=False,
        )
    embed = [
        ll["server"],
        "-m",
        EMBEDDER,
        "--embeddings",
        "--pooling",
        "mean",
        "-ngl",
        "99",
        "-fa",
        "on",
        "-c",
        "16384",
        "-b",
        "8192",
        "-ub",
        "8192",
        "-t",
        "4",
        "--host",
        "127.0.0.1",
        "--port",
        "8098",
    ]
    rerank = [
        ll["server"],
        "-m",
        RERANKER,
        "--rerank",
        "--pooling",
        "rank",
        "-ngl",
        "99",
        "-fa",
        "on",
        "-np",
        "4",
        "-c",
        "16384",
        "-b",
        "8192",
        "-ub",
        "3072",
        "-t",
        "4",
        "--host",
        "127.0.0.1",
        "--port",
        "8090",
    ]
    os.makedirs("/content/logs", exist_ok=True)
    with (
        open("/content/logs/embed.log", "wb") as embed_log,
        open("/content/logs/rerank.log", "wb") as rerank_log,
    ):
        procs = [
            subprocess.Popen(embed, env=env, stdout=embed_log, stderr=subprocess.STDOUT),
            subprocess.Popen(rerank, env=env, stdout=rerank_log, stderr=subprocess.STDOUT),
        ]
    wait(8098)
    wait(8090)
    return max(process.wait() for process in procs)


if __name__ == "__main__":
    raise SystemExit(main())
