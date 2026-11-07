"""Serve one GGUF on the rented box for an eval client that runs somewhere else.

    colabx -a pb env --llamacpp
    colabx -a pb job start labs/colab/serve_gguf.py --name serve -- \
        --model /content/models/v9/LFM3-1.7B-plain-Q4_K_M.gguf --port 8083 --ctx 16384
    bash labs/colab/tunnel.sh 8083

A detached job and not `colabx exec`: `exec` waits for the process, and a server waits for the VM.
The eval client then talks to `http://127.0.0.1:<port>` through the tunnel, see
`docs/colab-evals.md`.

`--jinja` is not cosmetic. Without the template llama-server cannot read
`chat_template_kwargs`, LFM3 falls back to `enable_thinking=true`, the answerer spends its budget
on thinking and the measured pipeline stops being the deployed pipeline.

The build comes from `--tag` (or `$COLABX_LLAMACPP_TAG`); the pinned release may predate the
architecture inside the file and then fails at load with `unknown model architecture: 'lfm3'`.
"""

from __future__ import annotations

import argparse
import subprocess
import sys

sys.path.insert(0, "/content/.colabx")

from prelude import llamacpp


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="path inside the box, /content/...")
    parser.add_argument("--port", type=int, default=8083)
    parser.add_argument("--ctx", type=int, default=16384, help="KV window; the eval rows decide")
    parser.add_argument("--threads", type=int, default=2, help="the box has two vCPU")
    parser.add_argument("--tag", default=None, help="llama.cpp release tag; default: pinned")
    args = parser.parse_args(argv)

    info = llamacpp(tag=args.tag)
    print({"server": info["server"], "cudart": info["cudart"]}, flush=True)
    print(
        f"serving {args.model} on :{args.port} ctx={args.ctx} tag={args.tag or 'pinned'}",
        flush=True,
    )
    return subprocess.call(
        [
            info["server"],
            "-m",
            args.model,
            "--host",
            "127.0.0.1",
            "--port",
            str(args.port),
            "--jinja",
            "-c",
            str(args.ctx),
            "-ngl",
            "99",
            "-fa",
            "on",
            "-t",
            str(args.threads),
            "--no-webui",
        ]
    )


if __name__ == "__main__":
    raise SystemExit(main())
