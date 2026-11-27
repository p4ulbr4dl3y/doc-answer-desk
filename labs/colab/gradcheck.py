"""Is a `grad_norm: nan` a reporting artifact or training that is quietly NaN?

v3 logged `nan` on step 1 and finite norms from step 5. v4 logged `nan` on step 5 as well, with
longer sequences - and the loss looked healthy, which is exactly the shape of a silent failure:
fp16 overflow gives an infinite norm, `clip_grad_norm_` turns the coefficient into NaN, and every
following parameter is NaN while nothing crashes. So this asks the only question that matters -
are the saved adapter weights finite - and asks it for both candidate lengths before any run is
paid for.

    colabx exec labs/colab/gradcheck.py      # arms from MAX_LENS, default "7168 6144 5120"
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

DATA_DIR = pathlib.Path(os.environ.get("DATA_DIR", "/content/plain-v2-trl"))
WORK = pathlib.Path("/content/gradcheck-data")
TAKE = int(os.environ.get("TAKE", "8"))
STEPS = int(os.environ.get("STEPS", "6"))
MAX_LENS = [int(x) for x in os.environ.get("MAX_LENS", "7168 6144 5120").split()]


def prepare() -> int:
    rows = [json.loads(line) for line in (DATA_DIR / "train.jsonl").read_text().splitlines()]
    rows.sort(key=lambda r: -sum(len(m["content"]) for m in r["prompt"]))
    WORK.mkdir(exist_ok=True)
    for name in ("val", "test"):
        (WORK / f"{name}.jsonl").write_bytes((DATA_DIR / f"{name}.jsonl").read_bytes())
    with (WORK / "train.jsonl").open("w") as sink:
        for row in rows[:TAKE]:
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")
    chars = sum(len(m["content"]) for m in rows[0]["prompt"])
    print(f"worst case: {TAKE} longest samples, first is {chars} chars", flush=True)
    return chars


def weights(out: pathlib.Path) -> str:
    """Finite or not - the whole point. A NaN adapter trains nothing and looks like progress."""
    from safetensors.torch import load_file

    tensors = load_file(str(out / "lora" / "adapter_model.safetensors"))
    bad = [k for k, v in tensors.items() if not bool(v.isfinite().all())]
    biggest = max(float(v.abs().max()) for v in tensors.values())
    b_keys = [k for k in tensors if "lora_B" in k]
    moved = sum(1 for k in b_keys if float(tensors[k].abs().sum()) > 0)
    return f"finite={not bad} max_abs={biggest:.4g} lora_B_written={moved}/{len(b_keys)}"


def run(max_len: int) -> None:
    out = pathlib.Path(f"/content/runs/gradcheck-{max_len}")
    subprocess.run(["rm", "-rf", str(out)], check=False)
    print(f"\n=== max_len {max_len}", flush=True)
    code = subprocess.call(
        [
            sys.executable,
            "-u",
            "/content/labs/lfm3_sft.py",
            "--data",
            str(WORK),
            "--out",
            str(out),
            "--epochs",
            "1",
            "--max-steps",
            str(STEPS),
            "--batch",
            "1",
            "--accum",
            "1",
            "--max-length",
            str(max_len),
            "--eval-steps",
            "1000",
            "--save-steps",
            "1000",
            "--merge",
        ]
    )
    metrics = [json.loads(line) for line in (out / "metrics.jsonl").read_text().splitlines()]
    trail = [
        (m["step"], None if m["loss"] is None else round(m["loss"], 4), m["grad_norm"])
        for m in metrics
    ]
    print(f"arm {max_len}: exit {code} steps {trail}", flush=True)
    print(f"arm {max_len}: {weights(out)}", flush=True)


def main() -> int:
    prepare()
    for max_len in MAX_LENS:
        run(max_len)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
