"""Fetch one LoRA checkpoint from the hub onto a probe box and record which one it is.

    python pull_adapter.py --repo p4ulbr4dl3y/ocrrag-lfm3-deep-lora-v2 --out /content/adapter

`--step 0` means the newest. The step is written to `<out>/STEP`, because the caller needs the
number after the fact: the probe asks for "the newest" and then has to point the model at
`checkpoint-<that number>`. A heredoc inside `colabx sh` swallowed this logic once already.
"""

from __future__ import annotations

import argparse
import pathlib

from huggingface_hub import HfApi, snapshot_download


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--step", type=int, default=0)
    parser.add_argument("--out", default="/content/adapter")
    args = parser.parse_args()

    names = HfApi().list_repo_files(args.repo, repo_type="model")
    steps = sorted(
        {int(name.split("-")[1].split("/")[0]) for name in names if name.startswith("checkpoint-")}
    )
    if not steps:
        raise SystemExit(f"no checkpoints on the hub: {args.repo}")
    step = args.step if args.step in steps else steps[-1]
    snapshot_download(args.repo, local_dir=args.out, allow_patterns=[f"checkpoint-{step}/*"])
    pathlib.Path(args.out, "STEP").write_text(str(step))
    print(f"adapter {step} of {steps[0]}..{steps[-1]} -> {args.out}/checkpoint-{step}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
