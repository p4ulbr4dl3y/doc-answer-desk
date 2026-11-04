"""Score finished eval runs, separately per kind, because the average hides the whole story.

`labs/lfm3_eval.py` prints one table for the set it just answered, and its numbers are defined in
`report()` - so this file calls that function instead of restating it. What it adds is the split
that matters: v3 answered the plain questions like a trained model and the table-cell questions like
a model that has never seen a table (0.750 against the provider's 0.882 on number recall). An
average over both kinds is how that stayed invisible.

    python labs/lfm3_report.py ~/.cache/ocrrag/eval/v4-q4km-test.jsonl \
        ~/.cache/ocrrag/eval/v3-q8-test.jsonl --kind table-cell
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]


def eval_module():
    spec = importlib.util.spec_from_file_location("lfm3_eval", ROOT / "labs" / "lfm3_eval.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["lfm3_eval"] = module
    spec.loader.exec_module(module)
    return module


def load(path: pathlib.Path) -> dict[str, dict]:
    """Read a finished eval file and trust the dataset's own label over its prose.

    `variant` is the label the row was built with; the gold text is what the teacher wrote. They
    agree for every JSON target, and they disagree for v4, which was exported without one.
    """
    records: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            row["gold_refused"] = row["variant"] == "refusal"
            records[f"{row['id']}:{row['variant']}"] = row
    return records


def main() -> int:
    parser = argparse.ArgumentParser(prog="lfm3_report", description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="+", type=pathlib.Path)
    parser.add_argument("--kind", default="all", help="table-cell, plain, or all")
    parser.add_argument("--label", action="append", default=[], help="one label per file")
    args = parser.parse_args()

    module = eval_module()
    labels = args.label or [path.stem for path in args.files]
    for label, path in zip(labels, args.files, strict=False):
        records = load(path)
        kinds = sorted({row["kind"] for row in records.values()})
        for kind in [*kinds, "all"] if args.kind == "all" else [args.kind]:
            subset = {
                key: row for key, row in records.items() if kind == "all" or row["kind"] == kind
            }
            if not subset:
                continue
            print(f"\n=== {label} · {kind} · {path.name}")
            module.report(subset)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
