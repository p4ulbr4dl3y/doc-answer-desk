"""Download one file from the hub **on the box** - as a job, so no `sh` call waits out a gigabyte.

`eval.sh` used to fetch the model inside a single `colabx sh` call: on a fresh box that is a
1 GB download through one long-lived call, and a call that long has already wedged the session
more than once (the whole chain then stalls at `3/5` with the box looking dead to the watcher).
A job is detached, so the same download cannot hold the channel.
"""

from __future__ import annotations

import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--file", required=True)
    parser.add_argument("--dir", required=True)
    parser.add_argument("--repo-type", default="model")
    parser.add_argument("--token-file", default=None)
    args = parser.parse_args()

    from huggingface_hub import hf_hub_download

    token = None
    if args.token_file:
        token = Path(args.token_file).read_text(encoding="utf-8").strip()
    path = hf_hub_download(
        args.repo, args.file, repo_type=args.repo_type, token=token, local_dir=args.dir
    )
    print(f"{path} {Path(path).stat().st_size} bytes", flush=True)


if __name__ == "__main__":
    main()
