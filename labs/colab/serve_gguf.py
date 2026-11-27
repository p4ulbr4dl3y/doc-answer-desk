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
That is why the default below is `b12192` and not whatever the prelude pins: a stand that serves
an LFM3 GGUF and dies at load has measured nothing, and the failure reads like a rig problem.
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
    parser.add_argument(
        "--ctx",
        type=int,
        default=0,
        help="KV window, divided between the slots; 0 means slots * 12288",
    )
    parser.add_argument("--threads", type=int, default=2, help="the box has two vCPU")
    # `--slots` is the whole point of a rented card for a stand: the eval client is serial, so one
    # slot means the GPU waits out every round trip. `ctx` is *divided* between slots - four slots
    # of a 9.4k prompt need four times the 9.4k that was enough for one - and `stand.sh` runs
    # exactly this many clients, so the two numbers have to agree or rows die mid-run.
    parser.add_argument(
        "--slots", type=int, default=4, help="parallel slots; match stand.sh --shards"
    )
    # Prompt processing is where a stand spends its time (9.4k tokens per folded row, ~90 out).
    # The default `-ub 512` splits that into nineteen ubatches; at 2048 it is five, and the same
    # window comes back in fewer, larger GEMMs.
    parser.add_argument("--batch", type=int, default=2048)
    parser.add_argument("--ubatch", type=int, default=2048)
    parser.add_argument(
        "--tag",
        default="b12192",
        help="llama.cpp release tag; b12192 is the first that knows `lfm3`",
    )
    args = parser.parse_args(argv)

    # What one row of a folded window costs: five fragments of 3200 characters of Russian (~2.2
    # chars/token) plus the 2437-character system prompt. A v2 stand died with
    # `n_prompt_tokens 9361, n_ctx 8192` because this was estimated at 5.9k and `ctx` is *divided*
    # between the slots, so the row was lost as an `error` and the report read as a model failure.
    per_slot = 12288
    if not args.ctx:
        args.ctx = args.slots * per_slot
    if args.ctx < args.slots * per_slot:
        print(
            f"ctx {args.ctx} / slots {args.slots} = {args.ctx // args.slots} на слот: строке нужно "
            f"~9400 токенов (пять фрагментов по 3200 + системный промпт), подними --ctx до "
            f"{args.slots * per_slot}",
            file=sys.stderr,
        )

    info = llamacpp(tag=args.tag)
    print({"server": info["server"], "cudart": info["cudart"]}, flush=True)
    print(
        f"serving {args.model} on :{args.port} ctx={args.ctx} slots={args.slots} "
        f"ub={args.ubatch} tag={args.tag}",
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
            "-np",
            str(args.slots),
            "-b",
            str(args.batch),
            "-ub",
            str(args.ubatch),
            "--no-webui",
        ]
    )


if __name__ == "__main__":
    raise SystemExit(main())
