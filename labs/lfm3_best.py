"""Which checkpoint of a run is the one worth serving.

`trainer_state.json` looks like it answers this (`best_model_checkpoint`) and on a run that trained
in one sitting it does. A run that was resumed does not: training restarts with no remembered best,
`transformers` says so plainly -

    The best checkpoint ... recorded in the resumed state does not exist anymore. Ignoring it

- and the surviving `best_model_checkpoint` describes only the last session. v4 lost its session
three times in one night, so trusting that field would throw away the best weights of the run.

So scan every checkpoint the hub holds, read the eval history each one carries, and take the
global minimum. Ties go to the earliest step: the later one has seen more data for the same loss,
which is not the same thing as being better.

    python labs/lfm3_best.py --repo p4ulbr4dl3y/ocrrag-lfm3-plain-lora-v4
"""

from __future__ import annotations

import argparse
import json
import pathlib
import tempfile

from huggingface_hub import HfApi, hf_hub_download


def evals_of(state: dict) -> list[tuple[int, float]]:
    return [
        (int(row["step"]), float(row["eval_loss"]))
        for row in state.get("log_history") or []
        if "eval_loss" in row and "step" in row
    ]


def main() -> int:
    parser = argparse.ArgumentParser(prog="lfm3_best", description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--cache", type=pathlib.Path, default=pathlib.Path(tempfile.gettempdir()))
    args = parser.parse_args()

    api = HfApi()
    files = api.list_repo_files(args.repo, repo_type="model")
    checkpoints = sorted(
        {name.split("/")[0] for name in files if name.startswith("checkpoint-")},
        key=lambda name: int(name.split("-")[1]),
    )
    if not checkpoints:
        print(f"no checkpoints in {args.repo}")
        return 1

    table: list[tuple[int, float, str]] = []
    for name in checkpoints:
        if f"{name}/trainer_state.json" not in files:
            print(f"{name}: no trainer_state.json")
            continue
        path = hf_hub_download(
            args.repo, f"{name}/trainer_state.json", repo_type="model", cache_dir=args.cache
        )
        state = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        rows = evals_of(state)
        for step, loss in rows[-1:]:  # the newest eval in that file describes this checkpoint
            table.append((step, loss, name))

    if not table:
        print("no eval history anywhere")
        return 1

    for step, loss, name in table:
        print(f"{name:>16}  step {step:>4}  eval_loss {loss:.5f}")
    best_step, best_loss, best_name = min(table, key=lambda row: (row[1], row[0]))
    print(f"BEST {best_name} step={best_step} eval_loss={best_loss:.5f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
