"""One JSON per call: what a watcher needs to know about the box, and nothing else.

    colabx -a pb exec --timeout 120 labs/colab/probe.py --ports 8083 9101

It runs *on* the box, so it sees what a stand sees: the card, the VRAM in use, the free space of
the one-session scratch disk, and whether the ports a stand needs are answering. Being a python
file rather than a shell one-liner is the point - the same question asked in `sh` needs four layers
of quoting, and a watcher that mis-quotes itself reports a healthy box or dies silently.

`gpu` is empty when `nvidia-smi` is missing or sees no card, which is the state after Colab
reclaims the GPU: the stand then runs on two vCPU and every number it prints afterwards is a
different experiment.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import urllib.error
import urllib.request


def gpu_field(field: str) -> str:
    try:
        out = subprocess.run(
            ["nvidia-smi", f"--query-gpu={field}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip().splitlines()[0].strip() if out.stdout.strip() else ""


# Five seconds, not three: on a busy card `/health` waits behind four slots of prompt processing,
# and a watcher that calls a working server dead is a watcher that gets ignored. `watch.sh` still
# needs `MAX_FAILS` consecutive misses, because a false alarm costs more than a late one.
def port_up(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError):
        return False


def disk_free_gb(path: str) -> float:
    try:
        return round(shutil.disk_usage(path).free / 1024**3, 1)
    except OSError:
        return -1.0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ports", type=int, nargs="*", default=[])
    parser.add_argument("--path", default="/content")
    args = parser.parse_args(argv)

    vram = gpu_field("memory.used")
    total = gpu_field("memory.total")
    print(
        json.dumps(
            {
                "gpu": gpu_field("name"),
                "vram_used": int(vram) if vram.isdigit() else -1,
                "vram_total": int(total) if total.isdigit() else -1,
                "disk_free_gb": disk_free_gb(args.path),
                "disk_path": args.path,
                "ports": {str(port): port_up(port) for port in args.ports},
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
