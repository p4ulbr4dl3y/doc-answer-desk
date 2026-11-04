"""Turn the built dataset into what TRL wants: a prompt and a completion, nothing else.

The sample already holds the prompt production sends (`messages`, built by the answerer's own
`select_hits`/`user_message`) and the answer the model actually gave (`target.text`). TRL's
`SFTTrainer` with `completion_only_loss=True` needs exactly those two columns, so this pass is
a rename, a filter and a non-reasoning flag - no rewriting, or the train/serve gap opens.

    uv run python labs/lfm3_export.py --dataset ~/.cache/ocrrag/sft/dataset/plain-v1.jsonl \
        --out ~/.cache/ocrrag/sft/dataset/plain-v1-trl
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import pathlib
import random
import re
import sys
from typing import Any

from lfm3_compact import BUDGETS, compact_to_budget, compact_window

CITATION = re.compile(r"\s*\[[0-9a-f]{16}\]")

# The answerer serves in non-reasoning mode: teaching thinking traces we never send would be
# teaching a model we do not run. TRL passes this column to `apply_chat_template`.
TEMPLATE_KWARGS = {"enable_thinking": False}


def _row_system(row: dict) -> str:
    for message in row.get("prompt") or row.get("messages") or []:
        if isinstance(message, dict) and message.get("role") == "system":
            return message.get("content") or ""
    return ""


def _system_sha(row: dict) -> str:
    system = _row_system(row)
    return hashlib.sha256(system.encode("utf-8")).hexdigest()[:16] if system else ""


def want_json_verdict(system_prompt: str) -> bool:
    """Does this system prompt ask for the typed verdict the answerer serves?

    Deliberately textual: the prompt is written by another package, and the only durable contract
    between the two is the words in it. Both markers must be present, so a prompt that merely
    mentions JSON somewhere does not force the flag.
    """
    text = system_prompt.lower()
    return '"refusal"' in text and "json" in text


def main() -> int:
    parser = argparse.ArgumentParser(prog="lfm3_export", description=__doc__.splitlines()[0])
    parser.add_argument("--dataset", required=True, help="plain-v1.jsonl from sft_report")
    parser.add_argument("--out", required=True, help="directory for train/val/test jsonl")
    parser.add_argument(
        "--compact",
        action="store_true",
        help="top blocks whole, tail trimmed, table markup rendered as text (see lfm3_compact)",
    )
    parser.add_argument(
        "--fit-tokens",
        type=int,
        default=0,
        help="tighten the tail per sample until the real tokenized prompt fits (needs --tokenizer)",
    )
    parser.add_argument("--tokenizer", default="LiquidAI/LFM3-1.7B")
    parser.add_argument(
        "--shuffle-seed",
        type=int,
        default=42,
        dest="shuffle_seed",
        help="shuffle each split with this seed (-1 keeps the merge order); the trainer's "
        "data_seed must match it",
    )
    parser.add_argument(
        "--fit-chars",
        type=int,
        default=0,
        help="tighten the tail per sample until the prompt fits this many characters",
    )
    parser.add_argument("--full-hits", type=int, default=3)
    parser.add_argument("--tail-chars", type=int, default=800)
    parser.add_argument("--no-markup", action="store_true", help="keep raw <td> soup")
    parser.add_argument(
        "--system-prompt-file",
        default="",
        help="replace the system message with this text: train on the prompt we serve",
    )
    parser.add_argument(
        "--strip-refusal-citations",
        action="store_true",
        help="refusals must not carry [id]; the served prompt forbids it (18/408 rows broke it)",
    )
    parser.add_argument(
        "--json-target",
        action="store_true",
        help='wrap the completion as {"answer": ..., "refusal": bool} (json_verdict shape)',
    )
    parser.add_argument(
        "--keep-unverified",
        action="store_true",
        dest="keep_unverified",
        help="train on answers whose reference is not in them (default: drop them)",
    )
    parser.add_argument(
        "--keep-thinking",
        action="store_true",
        help="ask for reasoning mode instead (not what the answerer serves)",
    )
    args = parser.parse_args()

    rows = [
        json.loads(line)
        for line in pathlib.Path(args.dataset).expanduser().read_text(encoding="utf-8").splitlines()
    ]
    # `usable: false` marks rows the builder kept for the record and must never train on: a
    # window that never showed the fragment, a teacher that refused with the fact in front of
    # it, a negative that answered anyway. Rows built before that flag existed are all usable.
    dropped = [row for row in rows if row["meta"].get("usable", True) is False]
    if dropped:
        counted: collections.Counter[str] = collections.Counter(
            row["meta"]["variant"] for row in dropped
        )
        print(f"dropped unusable: {dict(counted)}")
    rows = [row for row in rows if row["meta"].get("usable", True) is not False]
    # The gate is spelled once, in `sft_build.fact_in`, so a row built in March and a row built
    # today are judged by the same rule. 83 of the 885 plain-v1 positives fail it: the answer
    # does not contain the number the question was made from, and training on that teaches a
    # wrong cell - the failure the v4 top-up exists to fix.
    if not args.keep_unverified:
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        import sft_build

        unverified = [
            row
            for row in rows
            if row["meta"]["variant"].startswith("positive")
            and row["target"].get("refused") is False
            and not sft_build.fact_in(row["target"]["text"], row.get("reference") or "")
        ]
        if unverified:
            print(f"dropped unverified: {len(unverified)} (reference is not in the answer)")
        rows = [row for row in rows if row not in unverified]
    out = pathlib.Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)

    system_prompt = ""
    if args.system_prompt_file:
        system_prompt = (
            pathlib.Path(args.system_prompt_file).expanduser().read_text(encoding="utf-8")
        )
        if not system_prompt.strip():
            raise SystemExit(f"--system-prompt-file {args.system_prompt_file} is empty")
        digest = hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()[:16]
        print(f"system prompt: {len(system_prompt)} chars, sha256 {digest}")
    if (
        args.json_target
        and not args.system_prompt_file
        and not want_json_verdict(rows[0]["messages"][0]["content"])
    ):
        print(
            "warning: json targets without --system-prompt-file - the prompt does not ask for them"
        )
    # A prompt that asks for a JSON verdict and a target that is prose is an adapter that answers in
    # prose. That is exactly what v4 was: 366 steps, eval 0.21198, and on the test split 0/109
    # structured verdicts, because the export ran without `--json-target` and recorded the fact in
    # `meta.target_json`. The flag is not a formatting preference, it is half of what is served.
    served = system_prompt or rows[0]["messages"][0]["content"]
    if want_json_verdict(served) and not args.json_target:
        raise SystemExit(
            'this prompt asks for the {"answer", "refusal"} object, so the target must be one: '
            "pass --json-target (v4 trained without it and learned to answer in prose)"
        )

    # Two generations of the builder are one dataset only if they agree on the system message. On
    # 4 November 1086 of 1756 rows carried a 258-character prompt that was only the trailing JSON
    # block - "по правилам выше" with nothing above it - and the rows with no hash at all were the
    # ones that could not be told apart afterwards. One prompt per dataset, asserted here.
    prompts = {_row_system(row) for row in rows}
    if len(prompts) > 1:
        sizes = sorted(len(p) for p in prompts)
        raise SystemExit(
            f"the dataset has {len(prompts)} distinct system prompts (sizes {sizes}): "
            "repair it with labs/sft_prompt_fix.py before exporting"
        )
    own = _row_system(rows[0])
    if system_prompt and own and own != system_prompt:
        raise SystemExit(
            "--system-prompt-file does not match the prompt inside the dataset "
            f"({len(system_prompt)} chars vs {len(own)}): the export cannot serve two prompts"
        )

    tok = None
    if args.fit_tokens:
        # Characters are a bad proxy here: table prompts carry digits and separators that
        # tokenize at ~1.9 chars/token against ~2.8 for prose, so a char budget under-fits
        # exactly the samples that matter. Count real tokens instead.
        from transformers import AutoTokenizer

        tok = AutoTokenizer.from_pretrained(args.tokenizer, trust_remote_code=True)
        print(f"tokenizer: {args.tokenizer}, target {args.fit_tokens} tokens")

    def tokens_of(messages: list[dict[str, str]], completion: str) -> int:
        """Whole training sample, completion included: the budget must cover the answer.

        Fitting only the prompt lets `max_length` truncate the completion, and the loss lives
        there - the sample would teach a cut answer or nothing at all.
        """
        text = tok.apply_chat_template(  # type: ignore[union-attr]
            [*messages, {"role": "assistant", "content": completion}],
            tokenize=False,
            add_generation_prompt=False,
            **TEMPLATE_KWARGS,
        )
        return len(tok(text, add_special_tokens=False)["input_ids"])  # type: ignore[union-attr]

    kwargs = dict(TEMPLATE_KWARGS)
    if args.keep_thinking:
        kwargs = {"enable_thinking": True}

    repaired = 0
    by_split: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    used: collections.Counter[str] = collections.Counter()
    stats: dict[str, dict[str, float]] = collections.defaultdict(
        lambda: {"chars": 0.0, "rows": 0.0, "fallback": 0.0, "ratio": 0.0}
    )
    for row in rows:
        prompt = [m for m in row["messages"] if m["role"] != "assistant"]
        if system_prompt:
            prompt = [
                dict(m, content=system_prompt) if m["role"] == "system" else m for m in prompt
            ]
        # The refusal flag is the typed fact the served schema carries, so it has to be in the
        # target the model learns: `refusal` true, not a phrase the schema ignores.
        completion_text = row["target"]["text"]
        if args.strip_refusal_citations and row["meta"]["variant"] == "refusal":
            # The plugin drops citations from a refused answer, so serving is clean either way, but
            # a target that violates the rule teaches the model to violate it.
            stripped = CITATION.sub("", completion_text).replace("  ", " ").strip()
            if stripped != completion_text:
                repaired += 1
            completion_text = stripped
        if args.json_target:
            completion_text = json.dumps(
                {"answer": completion_text, "refusal": row["meta"]["variant"] == "refusal"},
                ensure_ascii=False,
            )
        if args.compact:
            prompt = [dict(m) for m in prompt]
            split = row["meta"]["split"]
            for message in prompt:
                if message["role"] != "user":
                    continue
                head, sep, window = message["content"].partition("Уже найденные фрагменты:\n")
                if not sep:
                    continue
                if args.fit_tokens and tok is not None:
                    # Loose budget first, then tighten only while the real token count is over.
                    # If the tightest budget still misses, keep it and let the trainer drop the
                    # sample - a truncated answer teaches noise.
                    for full_hits, tail in BUDGETS:
                        shrunk, report = compact_window(
                            window,
                            reference=row["meta"].get("reference") or "",
                            full_hits=full_hits,
                            tail_chars=tail,
                            markup=not args.no_markup,
                        )
                        report["budget"] = f"full={full_hits},tail={tail}"
                        message["content"] = head + sep + shrunk
                        if (
                            report["fallback"]
                            or tokens_of(prompt, completion_text) <= args.fit_tokens
                        ):
                            break
                    stats[split]["chars"] += len(message["content"])
                    stats[split]["rows"] += 1
                    stats[split]["fallback"] += 1 if report["fallback"] else 0
                    stats[split]["ratio"] += report.get("ratio", 1.0)
                    used[report["budget"]] += 1
                    continue
                if args.fit_chars:
                    shrunk, report = compact_to_budget(
                        window,
                        reference=row["meta"].get("reference") or "",
                        chars=max(args.fit_chars - len(head), 2000),
                        markup=not args.no_markup,
                    )
                else:
                    shrunk, report = compact_window(
                        window,
                        reference=row["meta"].get("reference") or "",
                        full_hits=args.full_hits,
                        tail_chars=args.tail_chars,
                        markup=not args.no_markup,
                    )
                message["content"] = head + sep + shrunk
                stats[split]["chars"] += len(message["content"])
                stats[split]["rows"] += 1
                stats[split]["fallback"] += 1 if report["fallback"] else 0
                stats[split]["ratio"] += report["ratio"]
                stats[split]["budgets"] = stats[split].get("budgets", 0) + 0
                budget = report.get("budget")
                if budget:
                    used[budget] += 1
        completion = [{"role": "assistant", "content": completion_text}]
        if not prompt or not completion_text:
            continue
        by_split[row["meta"]["split"]].append(
            {
                "prompt": prompt,
                "completion": completion,
                "chat_template_kwargs": kwargs,
                "meta": {
                    "id": row.get("id")
                    or f"{row['meta'].get('chunk_id', '')}:{row['meta']['variant']}",
                    "variant": row["meta"]["variant"],
                    "document_id": row["meta"]["document_id"],
                    "kind": row["meta"]["kind"],
                    "reference": row["reference"],
                    # Provenance about the row, not about this invocation. It used to be the hash
                    # of the export's own `--system-prompt-file`, which is empty when the flag is
                    # not passed - so 1756 of 1756 rows shipped with `system_prompt_sha: ""` and the
                    # guard that was supposed to prove prompt agreement proved nothing.
                    "system_prompt_sha": _system_sha(row),
                    "target_json": args.json_target,
                },
            }
        )

    for split, items in sorted(by_split.items()):
        # Order is not a design decision, so it must not be an accident either. Written as the
        # merge produced it, train.jsonl is one run's positives, then its refusals, then the
        # next run: two epochs of that teach a schedule of modes instead of a distribution, and
        # whether the trainer shuffles is a property of the trainer's version, not of the data.
        # The same seed goes to the trainer as `data_seed`, so the order is reproducible.
        if args.shuffle_seed >= 0:
            random.Random(args.shuffle_seed).shuffle(items)
        path = out / f"{split}.jsonl"
        with path.open("w", encoding="utf-8") as sink:
            for item in items:
                sink.write(json.dumps(item, ensure_ascii=False) + "\n")
        variants = collections.Counter(i["meta"]["variant"] for i in items)
        prompt_chars = sum(sum(len(m["content"]) for m in i["prompt"]) for i in items)
        note = ""
        if args.compact and stats[split]["rows"]:
            rows_n = stats[split]["rows"]
            note = (
                f", compacted to {stats[split]['ratio'] / rows_n:.0%} of the window "
                f"(fallbacks {int(stats[split]['fallback'])})"
            )
        print(
            f"{split}: {len(items)} samples, avg prompt {prompt_chars // len(items)} chars{note}, "
            f"{dict(variants)}"
        )
    if used:
        print(f"budgets used: {dict(used)}")
    if args.strip_refusal_citations:
        print(f"refusal targets with citations stripped: {repaired}")
    if args.shuffle_seed >= 0:
        print(f"shuffled with seed {args.shuffle_seed} (pass --shuffle-seed -1 to keep the order)")
    print(f"written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
