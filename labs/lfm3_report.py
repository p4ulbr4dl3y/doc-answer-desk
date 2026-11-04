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
import statistics
import sys

from facts import invented, number_recall, numbers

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


def numbers_block(subset: dict[str, dict]) -> dict:
    """Facts, not phrasing: gold numbers found, and numbers the answer made up.

    Similarity cannot separate two wrong answers, and it rewards the one that sounds more like the
    teacher. This block answers the two questions that can be answered without the fragments: did
    the answer carry the gold's figures, and did it state figures that exist nowhere in the task.
    """
    answerable = {k: r for k, r in subset.items() if not r.get("gold_refused")}
    refusals = {k: r for k, r in subset.items() if r.get("gold_refused")}
    gold_facts = {
        k: numbers(r.get("gold_answer") or "") - numbers(r.get("question") or "")
        for k, r in answerable.items()
    }
    with_numbers = {k: r for k, r in answerable.items() if gold_facts[k]}
    recalls = []
    exact = 0
    for row in with_numbers.values():
        recall = number_recall(
            row.get("gold_answer") or "",
            row.get("answer") or row.get("text") or "",
            row.get("question") or "",
        )
        if recall is None:
            continue
        recalls.append(recall)
        exact += int(recall == 1.0)
    made_up = {}
    for key, row in answerable.items():
        extra = invented(
            row.get("gold_answer") or "",
            row.get("question") or "",
            row.get("answer") or row.get("text") or "",
        )
        if extra:
            made_up[key] = extra
    # A refusal that states a figure is answering while claiming it cannot: the prompt forbids it.
    noisy_refusals = [
        key
        for key, row in refusals.items()
        if invented("", row.get("question") or "", row.get("answer") or row.get("text") or "")
    ]
    return {
        "with_numbers": len(with_numbers),
        "answerable": len(answerable),
        "recall_mean": round(statistics.fmean(recalls), 3) if recalls else None,
        "recall_p50": round(statistics.median(recalls), 3) if recalls else None,
        "exact": exact,
        "invented_rows": len(made_up),
        "invented_values": sum(len(v) for v in made_up.values()),
        "refusals": len(refusals),
        "refusals_with_numbers": len(noisy_refusals),
    }


def print_numbers(stats: dict) -> None:
    if not stats["with_numbers"]:
        print("  numbers: no answerable row carries a gold figure")
    else:
        print(
            f"  numbers: gold figures in {stats['with_numbers']}/{stats['answerable']}"
            " answerable rows"
            f" | recall mean {stats['recall_mean']:.2f} p50 {stats['recall_p50']:.2f}"
            f" | all figures present {stats['exact']}/{stats['with_numbers']}"
        )
    if stats["invented_rows"]:
        print(
            f"  invented: {stats['invented_rows']} rows state {stats['invented_values']} figures"
            " that are in neither the gold nor the question"
        )
    else:
        print("  invented: none")
    if stats["refusals"]:
        print(f"  refusals: {stats['refusals_with_numbers']}/{stats['refusals']} state a number")


def main() -> int:
    parser = argparse.ArgumentParser(prog="lfm3_report", description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="+", type=pathlib.Path)
    parser.add_argument(
        "--kind", default="all", help="table (also spelled table-cell), plain, or all"
    )
    parser.add_argument("--label", action="append", default=[], help="one label per file")
    parser.add_argument("--json", action="store_true", help="machine-readable numbers only")
    args = parser.parse_args()

    # The prose in the docs calls this kind `table-cell` while the rows call it `table`; refusing an
    # alias costs nothing and the silent empty report cost an afternoon.
    kind = {"table-cell": "table"}.get(args.kind, args.kind)
    module = eval_module()
    labels = args.label or [path.stem for path in args.files]
    result: list[dict] = []
    for label, path in zip(labels, args.files, strict=False):
        records = load(path)
        kinds = sorted({row["kind"] for row in records.values()})
        # `--kind table-cell` matched nothing for a whole afternoon because the eval rows call that
        # kind `table`: the report printed an empty line and looked like a broken run.
        if kind != "all" and kind not in kinds:
            print(
                f"{path.name}: no rows of kind {kind!r}; the file has {', '.join(kinds)}",
                file=sys.stderr,
            )
            return 2
        for current in [*kinds, "all"] if kind == "all" else [kind]:
            subset = {
                key: row
                for key, row in records.items()
                if current == "all" or row["kind"] == current
            }
            if not subset:
                continue
            if args.json:
                result.append({"label": label, "kind": current, **numbers_block(subset)})
                continue
            print(f"\n=== {label} · {current} · {path.name}")
            module.report(subset)
            print_numbers(numbers_block(subset))
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
