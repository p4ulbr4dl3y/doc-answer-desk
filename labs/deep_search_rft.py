"""Rejection-sampling fine-tuning for the searcher: keep its own turns only where they earned it.

The searcher dataset is already labelled correctly - the builder cuts each trace at the first window
that holds the source chunk and calls that `stop`. Training on it taught the *shape* of the ending
and not the *test* for it: on the served stand the model finished 21 of 22 turns, stopped blind 7
times, and claimed a find on 9 of 22 questions whose document had been removed. So more of the same
rows will not help; what is missing is the model's own wrong turns as *rejected* examples, which SFT
cannot take directly.

Rejection sampling is the cheap way round it: ask the model for a turn on a prompt whose evidence is
known, score the answer with `deep_search_reward`, and keep only the turns that earned the reward.
The model then learns from a correction of its own distribution - and the result is a dataset, which
can be audited row by row, instead of an opaque policy gradient.

Two stages, because sampling every prompt is waste:

    greedy   one deterministic turn per prompt; prompts whose greedy turn is already right are
             dropped - there is nothing to correct there;
    sample   `--samples` turns at temperature on the rejected prompts, keep the accepted ones.

What "right" means per family, and why the reward alone is not the whole rule:

* `stop` (the prompt's window holds the source chunk): the earned turn is
  `finish_search(found=true)`;
* `give-up` (the window never held it): `finish_search(found=false)` - the reward pays zero for it,
  which is the honest ending, not a mistake;
* `search` (the fact is still ahead): a `search_documents` call with at least one query not already
  in the dialogue. A mid-loop action is not a termination, so the reward's terms do not apply to it;
  ending the loop there would lose the fact the trace went on to find.

    python labs/deep_search_rft.py --rows ~/.cache/ocrrag/sft/dataset/deep-search-v1/train.jsonl \\
        --out ~/.cache/ocrrag/sft/rft/search-v1 --endpoint http://127.0.0.1:8081 --samples 4
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import pathlib
import sys
import time
import urllib.parse

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

from deep_rollout_eval import ServerPolicy, found_flag, queries_of  # noqa: E402

FAMILIES = ("search", "stop", "give-up")
FINISH = "finish_search"
SEARCH = "search_documents"


def family_of(row: dict) -> str:
    return str((row.get("meta") or {}).get("variant") or "")


def covered_of(row: dict) -> bool:
    """Sharp coverage: the chunk came back from a tool, the same read the stand uses."""
    return bool((row.get("meta") or {}).get("found_by_source_chunk"))


def executed_queries(row: dict) -> set[str]:
    """Every query the dialogue already ran, from the two places the prompt records them.

    The searcher's own prior calls sit in the prompt as assistant messages with `tool_calls`; the
    recovery block in the system prompt repeats them as `Уже выполненные запросы: a; b`.
    """
    seen: set[str] = set()
    for message in row.get("prompt") or []:
        if message.get("role") == "assistant":
            for call in message.get("tool_calls") or []:
                function = call.get("function") or call
                arguments = function.get("arguments")
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except ValueError:
                        continue
                seen.update(queries_of({"arguments": arguments or {}}))
        elif message.get("role") == "system":
            for line in str(message.get("content") or "").splitlines():
                prefix = "Уже выполненные запросы:"
                if line.startswith(prefix):
                    seen.update(
                        part.strip() for part in line[len(prefix) :].split(";") if part.strip()
                    )
    return seen


def decide(row: dict) -> str:
    """Which family the prompt belongs to, checked against the evidence it carries.

    The dataset's `stop` label is sharp for 428 of 439 rows; the remaining 11 rest on the loose
    matcher (`found_verbatim` without the source chunk). Rejection sampling scores with the sharp
    rule, so those rows would punish the label they teach - they are skipped, not silently kept.
    """
    family = family_of(row)
    if family not in FAMILIES:
        raise ValueError(f"unknown family {family!r} for {row.get('meta', {}).get('id')}")
    if family == "stop" and not covered_of(row):
        return "loose-label"
    if family in ("search", "give-up") and covered_of(row):
        # A prompt that already holds the evidence must not be labelled as a search or a give-up.
        return "label-conflict"
    return family


def accepted(row: dict, call: dict) -> bool:
    """Does this turn earn its place in the set?"""
    family = decide(row)
    name = str(call.get("name") or "")
    if family == "stop":
        return name == FINISH and found_flag(call.get("arguments")) is True
    if family == "give-up":
        return name == FINISH and found_flag(call.get("arguments")) is False
    if family == "search":
        if name != SEARCH:
            return False
        queries = [str(query).strip() for query in queries_of(call)]
        return bool(queries) and any(query not in executed_queries(row) for query in queries)
    return False


def first_call(reply: dict) -> dict | None:
    calls = reply.get("tool_calls") or []
    if not calls:
        return None
    call = calls[0]
    function = call.get("function") or {}
    arguments = function.get("arguments")
    return {"name": function.get("name"), "arguments": arguments, "raw": call}


def completion_of(call: dict) -> list[dict]:
    """The sampled turn in the shape the training rows use - `content: null` plus one tool call."""
    function = call["raw"].get("function") or {}
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        arguments = json.loads(arguments)
    blob = json.dumps([function.get("name"), arguments], ensure_ascii=False, sort_keys=True)
    return [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": f"call-{hashlib.sha256(blob.encode()).hexdigest()[:12]}",
                    "type": "function",
                    "function": {"name": function.get("name"), "arguments": arguments},
                }
            ],
        }
    ]


def turn(policy: ServerPolicy, row: dict) -> dict | None:
    reply = policy.reply(row["prompt"], row.get("tools"), row.get("chat_template_kwargs") or {})
    return first_call(reply)


def candidates(rows: list[dict], caps: dict[str, int]) -> list[dict]:
    """Stratified by family, in file order: caps are per family, and a missing cap means "all"."""
    picked: list[dict] = []
    seen: collections.Counter[str] = collections.Counter()
    for row in rows:
        family = family_of(row)
        cap = caps.get(family)
        if cap is not None and seen[family] >= cap:
            continue
        seen[family] += 1
        picked.append(row)
    return picked


def parse_caps(values: list[str]) -> dict[str, int]:
    caps: dict[str, int] = {}
    for value in values:
        family, _, number = value.partition("=")
        if family not in FAMILIES:
            raise SystemExit(f"--cap {family}: must be one of {', '.join(FAMILIES)}")
        caps[family] = int(number)
    return caps


def greedy_rows(policy: ServerPolicy, rows: list[dict], out: pathlib.Path) -> list[dict]:
    """One deterministic turn per prompt; prompts it already gets right are not worth sampling."""
    rejected: list[dict] = []
    with out.open("w") as handle:
        for index, row in enumerate(rows, 1):
            if decide(row) in ("loose-label", "label-conflict"):
                continue
            started = time.monotonic()
            call = turn(policy, row)
            ok = bool(call) and accepted(row, call)
            handle.write(
                json.dumps(
                    {
                        "id": (row.get("meta") or {}).get("id"),
                        "family": family_of(row),
                        "call": call["name"] if call else None,
                        "accepted": ok,
                        "seconds": round(time.monotonic() - started, 1),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            handle.flush()  # a three-hour pass must survive the process it runs in
            print(
                f"{index}/{len(rows)} {family_of(row):8} {'ok' if ok else 'REJECT'} "
                f"{(call or {}).get('name')} {time.monotonic() - started:.0f}s",
                flush=True,
            )
            if not ok:
                rejected.append(row)
    return rejected


def sampled_rows(
    policy: ServerPolicy,
    rows: list[dict],
    out: pathlib.Path,
    *,
    samples: int,
    keep: int,
) -> list[dict]:
    """At most `keep` accepted turns per prompt: two identical lessons are still one lesson."""
    kept: list[dict] = []
    with out.open("w") as handle:
        for index, row in enumerate(rows, 1):
            taken = 0
            for sample in range(samples):
                call = turn(policy, row)
                if not call or not accepted(row, call):
                    continue
                built = dict(row)
                built["completion"] = completion_of(call)
                meta = dict(row.get("meta") or {})
                meta["id"] = f"{meta.get('id')}:rft{sample}"
                meta["rft"] = {"sample": sample, "family": family_of(row), "kept": taken}
                built["meta"] = meta
                handle.write(json.dumps(built, ensure_ascii=False) + "\n")
                kept.append(built)
                taken += 1
                print(f"{index}/{len(rows)} keep {meta['id']}", flush=True)
                if taken >= keep:
                    break
            if taken == 0:
                print(f"{index}/{len(rows)} nothing accepted", flush=True)
    return kept


def build(source: pathlib.Path, kept_path: pathlib.Path, out: pathlib.Path) -> dict:
    """Original rows plus the accepted turns; the validation split is copied, not regenerated."""
    source_rows = [json.loads(line) for line in source.read_text().splitlines() if line.strip()]
    kept = [json.loads(line) for line in kept_path.read_text().splitlines() if line.strip()]
    out.mkdir(parents=True, exist_ok=True)
    (out / "train.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in [*source_rows, *kept]) + "\n"
    )
    for name in ("val.jsonl", "test.jsonl"):
        sibling = source.parent / name
        if sibling.is_file():
            (out / name).write_text(sibling.read_text())
    report = {
        "source": str(source),
        "source_rows": len(source_rows),
        "sampled_rows": len(kept),
        "train": len(source_rows) + len(kept),
        "sampled_by_family": dict(collections.Counter(family_of(row) for row in kept)),
        "sampled_ids_unique": len({row["meta"]["id"] for row in kept}) == len(kept),
    }
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", required=True, help="train.jsonl of the searcher dataset")
    parser.add_argument("--out", required=True, help="working directory for the stages")
    parser.add_argument("--endpoint", default="http://127.0.0.1:8081")
    parser.add_argument("--samples", type=int, default=4)
    parser.add_argument("--keep", type=int, default=2, help="accepted turns kept per prompt")
    parser.add_argument("--max-new", type=int, default=256)
    parser.add_argument("--temperature", type=float, default=0.8)
    parser.add_argument("--cap", action="append", default=[], metavar="FAMILY=N")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--build-only", action="store_true")
    args = parser.parse_args()

    source = pathlib.Path(args.rows).expanduser()
    out = pathlib.Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    kept_path = out / "sampled.jsonl"

    if args.build_only:
        print(json.dumps(build(source, kept_path, out), ensure_ascii=False, indent=2))
        return 0

    rows = [json.loads(line) for line in source.read_text().splitlines() if line.strip()]
    picked = candidates(rows, parse_caps(args.cap))
    if args.limit:
        picked = picked[: args.limit]
    verdicts = {row["meta"]["id"]: decide(row) for row in rows}
    skipped = collections.Counter(
        verdict for verdict in verdicts.values() if verdict in ("loose-label", "label-conflict")
    )
    print(
        json.dumps(
            {"rows": len(rows), "candidates": len(picked), "skipped": dict(skipped)},
            ensure_ascii=False,
        ),
        flush=True,
    )

    policy = ServerPolicy(args.endpoint, max_new=args.max_new, temperature=0.0)
    rejected = greedy_rows(policy, picked, out / "greedy.jsonl")
    print(json.dumps({"greedy_rejected": len(rejected)}, ensure_ascii=False), flush=True)

    warm = ServerPolicy(args.endpoint, max_new=args.max_new, temperature=args.temperature)
    kept = sampled_rows(warm, rejected, kept_path, samples=args.samples, keep=args.keep)
    print(json.dumps({"sampled": len(kept)}, ensure_ascii=False), flush=True)
    print(json.dumps(build(source, kept_path, out), ensure_ascii=False, indent=2))
    # The dataset is the artefact; a checkpoint nobody can point at is not a result.
    print(urllib.parse.urlparse(args.endpoint).netloc, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
