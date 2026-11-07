"""Everything that must be true before the GPU session starts, in one pass.

`check` validates a row: the fact is in the prompt, the target is the next step, the split is
by document. This validates the *set*, and the difference matters because these failures look
exactly like a green check from the outside:

  parity     the checks render with `deep_render_check`'s own Jinja, the trainer renders with
             `transformers`. They agreed, and then `tojson` started escaping Cyrillic and the
             lengths were wrong by 1.7-3k tokens for a whole day. Parity is asserted here, on
             real rows, byte for byte;
  thinking   the LFM3 template inserts `` into every target. An empty block is the off mode;
             a non-empty one means the row carries reasoning that production never samples;
  targets    one prompt with two different targets teaches both. `check` counts repeated rows,
             not contradicted ones, so a question cut into two families passes it;
  repeats    `refuse` x4 is a decision; a fifth unmarked copy is a bug that survives the dup
             gate because the gate ignores `mix_copy`;
  leakage    the teacher thinks in English. An answer that opens with "Let me look" is a chain
             that leaked into the target and teaches prose the agent never ships.

    uv run --with jinja2 --with tokenizers --with transformers \
        python labs/deep_preflight.py --dir ~/.cache/ocrrag/sft/dataset/deep-v2 --window 25856
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import deep_v2_rows as rows_mod

THINK_OPEN = "<\uff5cthink\uff5c>"
THINK_CLOSE = "<\uff5c/\uff5cthink\uff5c>"
ASCII_WORD = re.compile(r"[A-Za-z]{2,}")
FAMILIES = ("answer", "first-search", "second-search", "refuse")
# A searcher set is cut from the same traces but its rows are decisions, not answers: `search`
# continues the loop, `stop` hands the window over, `give-up` says the corpus has nothing. The
# gates are the same gates; only the column that names the behaviour moves.
SEARCH_FAMILIES = ("search", "stop", "give-up")
PLAIN_FAMILIES = ("positive", "refusal")


def family_of(row: dict[str, Any], shape: str) -> str:
    """The behaviour a row teaches, named the way its own builder names it."""
    key = "variant" if shape in {"search", "plain"} else "family"
    return str(row["meta"].get(key))


class Report:
    """Collects gates so one failure does not hide the next one."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.failed = 0

    def gate(self, name: str, ok: bool, detail: str) -> None:
        self.lines.append(f"{'PASS' if ok else 'FAIL'}  {name:12} {detail}")
        if not ok:
            self.failed += 1

    def skip(self, name: str, why: str) -> None:
        self.lines.append(f"SKIP  {name:12} {why}")

    def dump(self) -> int:
        print("\n".join(self.lines))
        verdict = "готова к обучению" if not self.failed else f"НЕ готова: {self.failed} провалов"
        print(f"\n== {verdict}")
        return 1 if self.failed else 0


def families(rows: list[dict[str, Any]], shape: str = "answer") -> Counter:
    return Counter(family_of(row, shape) for row in rows)


def question_of(row: dict[str, Any]) -> str:
    """The user's question, normalized: two cuts of one question must not sit in two splits."""
    for message in row["prompt"]:
        if message.get("role") == "user":
            body = str(message.get("content") or "")
            return rows_mod.norm(body.split("Вопрос:", 1)[-1])
    return ""


def gate_check(report: Report, directory: Path, window: int) -> None:
    """`check` stays the source of truth for row shape; a preflight that re-implements it drifts."""
    for label, extra in (
        ("check", ["--render"]),
        # 99% and not 100%: the window is set by a memory fit, and the rows above it are
        # `refuse` transcripts with four searches - long, rare, and discarded by the trainer
        # itself ("dropped N over-long samples"). Raising the window to cover them costs
        # 1.8 GiB of a 15.6 GiB card for 0.6% of the rows, which the `window` gate prices below.
        ("tokens", ["--tokens", "--max-len", str(window), "--min-cover", "0.99"]),
    ):
        done = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).with_name("deep_v2_rows.py")),
                "check",
                "--dir",
                str(directory),
                *extra,
            ],
            capture_output=True,
            text=True,
        )
        try:
            payload = json.loads(done.stdout)
            problems = payload.get("problem_count", -1)
            detail = f"{problems} проблем, train {payload.get('train')} / val {payload.get('val')}"
            if problems:
                detail += f": {payload.get('problems', [])[:3]}"
        except json.JSONDecodeError:
            problems = -1
            detail = f"не разобрал отчёт: {done.stdout[-200:] or done.stderr[-200:]}"
        report.gate(label, problems == 0, detail)


def gate_parity(report: Report, every: list[dict[str, Any]], sample: int) -> None:
    """The trainer's renderer is `transformers`; the checks' renderer is our own Jinja copy."""
    try:
        import deep_render_check as rc
        from transformers import AutoTokenizer
    except ImportError as error:
        report.skip("parity", f"нет зависимости: {error}")
        return
    tokenizer = AutoTokenizer.from_pretrained("LiquidAI/LFM3-1.7B", trust_remote_code=False)
    template = rc.renderer(rc.template_path())
    mismatched: list[str] = []
    for row in every[:: max(1, len(every) // sample)][:sample]:
        ours = rc.render(
            template,
            [*row["prompt"], *row["completion"]],
            row.get("tools"),
            row.get("chat_template_kwargs") or {},
        )
        theirs = tokenizer.apply_chat_template(
            [*row["prompt"], *row["completion"]],
            tools=row.get("tools"),
            tokenize=False,
            add_generation_prompt=False,
        )
        # The tokenizer prepends BOS when it renders text; the trainer adds it once itself.
        if theirs.removeprefix("<|startoftext|>") != ours:
            mismatched.append(f"{row['meta']['id']} {len(theirs)} vs {len(ours)}")
    report.gate(
        "parity",
        not mismatched,
        f"{len(every[:: max(1, len(every) // sample)][:sample]) - len(mismatched)} рендеров "
        f"совпали с transformers{'; ' + '; '.join(mismatched[:3]) if mismatched else ''}",
    )


def gate_thinking(report: Report, every: list[dict[str, Any]]) -> None:
    """Off mode must be off twice: the row says so, and no rendered target carries thoughts.

    The template's default is `enable_thinking = true`, so a row that simply forgets the flag
    would train with reasoning and look identical in the stored messages.
    """
    import deep_render_check as rc

    template = rc.renderer(rc.template_path())
    enabled = [
        row["meta"]["id"]
        for row in every
        if row.get("chat_template_kwargs", {}).get("enable_thinking")
    ]
    bodies: list[str] = []
    for row in every:
        text = rc.render(
            template,
            [*row["prompt"], *row["completion"]],
            row.get("tools"),
            row.get("chat_template_kwargs") or {},
        )
        for match in re.finditer(re.escape(THINK_OPEN), text):
            if not text[match.end() :].startswith(THINK_CLOSE):
                bodies.append(row["meta"]["id"])
    report.gate(
        "thinking",
        not enabled and not bodies,
        f"строк с включённым thinking {len(enabled)}, с телом мыслей {len(bodies)}",
    )


def gate_targets(report: Report, train: list[dict[str, Any]], shape: str = "answer") -> None:
    """One prompt, two different *kinds* of target - both get learned.

    Two `first-search` rows over one state carrying different queries are not a conflict: either
    query is a correct move, and the loss sees two plausible ones. A conflict is the same prompt
    teaching a search and an answer, or an answer and a refusal - the model can only average.
    """
    by_prompt: dict[str, set[str]] = defaultdict(set)
    for row in train:
        key = rows_mod.fingerprint({"prompt": row["prompt"], "completion": []})
        by_prompt[key].add(family_of(row, shape))
    conflicts = {key: sorted(values) for key, values in by_prompt.items() if len(values) > 1}
    report.gate(
        "targets",
        not conflicts,
        f"{len(by_prompt)} различных промптов, семейных противоречий {len(conflicts)}"
        + (f": {list(conflicts.values())[:3]}" if conflicts else ""),
    )


def gate_repeats(
    report: Report, train: list[dict[str, Any]], val: list[dict[str, Any]], shape: str = "answer"
) -> None:
    """A copy must be byte-identical to a base row, must live in train, and must be counted."""
    base = {rows_mod.fingerprint(row) for row in train if not row["meta"].get("mix_copy")}
    copies = [row for row in train if row["meta"].get("mix_copy")]
    orphans = [row["meta"]["id"] for row in copies if rows_mod.fingerprint(row) not in base]
    in_val = [row["meta"]["id"] for row in val if row["meta"].get("mix_copy")]
    per_family = Counter(family_of(row, shape) for row in copies)
    report.gate(
        "repeats",
        not orphans and not in_val,
        f"копий {len(copies)} {dict(per_family)}, сирот {len(orphans)}, в val {len(in_val)}",
    )


COVERAGE = 0.99


def gate_window(
    report: Report, every: list[dict[str, Any]], window: int, shape: str = "answer"
) -> None:
    """The window is a memory decision: what does not fit is dropped, and it has to be named.

    A row above the window is not a data defect - `--max-length` discards it at training time,
    the same way `--longest` did during the probe. What would be a defect is losing a whole
    family to the fit without noticing, so the gate prints which families the window costs.
    """
    lengths = rows_mod.token_lengths(every)
    over = [
        (size, family_of(row, shape))
        for size, row in zip(lengths, every, strict=True)
        if size > window
    ]
    families = collections.Counter(family for _, family in over)
    covered = 1 - len(over) / max(len(lengths), 1)
    cost = ", ".join(f"{name} {count}" for name, count in sorted(families.items())) or "нет"
    report.gate(
        "window",
        covered >= COVERAGE,
        f"max {max(lengths)} при окне {window}, выше {len(over)} ({cost}); "
        f"под окном {covered * 100:.1f}%, p50 {sorted(lengths)[len(lengths) // 2]}, "
        f"сумма {sum(lengths) / 1e6:.2f} М",
    )


def gate_split(
    report: Report, train: list[dict[str, Any]], val: list[dict[str, Any]], shape: str = "answer"
) -> None:
    train_q = {question_of(row) for row in train}
    val_q = {question_of(row) for row in val}
    train_docs = {row["meta"].get("document_id") for row in train}
    val_docs = {row["meta"].get("document_id") for row in val}
    leaked = (train_q & val_q) - {""}
    docs = (train_docs & val_docs) - {""}
    got = families(val, shape)
    if shape == "search":
        wanted = SEARCH_FAMILIES
    elif shape == "plain":
        wanted = PLAIN_FAMILIES
    else:
        wanted = FAMILIES
    missing = [name for name in wanted if not got.get(name)]
    report.gate(
        "split",
        not leaked and not docs and not missing,
        f"вопросов в двух сплитах {len(leaked)}, документов {len(docs)}, "
        f"семей в val {len(got)} {dict(got)}" + (f", нет {missing}" if missing else ""),
    )


def gate_language(report: Report, every: list[dict[str, Any]], sample: int) -> None:
    """The teacher reasons in English. Leakage opens the target with prose the agent never ships,
    so the gate reads the opening, not the latin share: legal answers are dense with
    abbreviations (`НДФЛ`, `г.`, `ст.`) and a share threshold fails them for no reason."""
    opened_latin: list[str] = []
    mostly_latin: list[str] = []
    for row in every[:: max(1, len(every) // sample)][:sample]:
        body = str(row["completion"][0].get("content") or "").strip()
        if re.match(r"^(?:Let|The|I |We |Since|Here|Now|First|Okay|Sure)", body):
            opened_latin.append(f"{row['meta']['id']}: {body[:40]!r}")
            continue
        if len([char for char in body if char.isalpha()]) < 40:
            continue  # a short answer is a number and a citation; language is not its question
        letters = [char for char in body if char.isalpha()]
        if letters and sum(1 for char in letters if char.isascii()) / len(letters) > 0.4:
            mostly_latin.append(row["meta"]["id"])
    report.gate(
        "language",
        not opened_latin and not mostly_latin,
        f"открываются по-английски {len(opened_latin)}, почти целиком латиница {len(mostly_latin)}"
        + (f"; {opened_latin[:2]}" if opened_latin else ""),
    )


def show_samples(every: list[dict[str, Any]], shape: str = "answer") -> None:
    """Ten numbers are not the same as one row: the shape has to be read at least once."""
    for name in SEARCH_FAMILIES if shape == "search" else FAMILIES:
        row = next((item for item in every if family_of(item, shape) == name), None)
        if row is None:
            continue
        target = row["completion"][0]
        body = str(target.get("content") or "")
        calls = target.get("tool_calls") or []
        shape = "tool_call" if calls else "текст"
        print(
            f"--- {name:13} {shape:9} шагов {len(row['prompt'])} "
            f"цитат {len(rows_mod.CITE.findall(body))} | {body[:80]!r}"
        )


def to_trl(row: dict[str, Any]) -> dict[str, Any]:
    """A plain row as TRL sees it: `messages` plus the taught turn as `completion`.

    The gates below were written for the agent shapes and read `prompt`/`completion`; a plain row
    stores `messages` and `target`. Converting here keeps one set of gates for both, instead of a
    second, weaker preflight that would drift.
    """
    if "prompt" in row:
        return row
    target = row.get("target") or {}
    meta = dict(row.get("meta") or {})
    meta.setdefault("id", row.get("id", ""))
    meta.setdefault("reference", row.get("reference", ""))
    meta.setdefault("question", row.get("question", ""))
    return {
        "prompt": list(row.get("messages") or []),
        "completion": [{"role": "assistant", "content": str(target.get("text", ""))}],
        "meta": meta,
        "id": row.get("id", ""),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", default=str(rows_mod.STATE / "sft/dataset/deep-v2"))
    parser.add_argument("--window", type=int, default=25856)
    parser.add_argument("--sample", type=int, default=40, help="строк на рендер-гейты")
    parser.add_argument("--no-check", action="store_true", help="пропустить подпроцесс `check`")
    parser.add_argument(
        "--shape",
        choices=("answer", "search", "plain"),
        default="answer",
        help="search: строки искателя (prompt/completion), plain: messages/target",
    )
    args = parser.parse_args(argv)

    directory = Path(args.dir).expanduser()
    train = rows_mod.read_rows(directory / "train.jsonl")
    val = rows_mod.read_rows(directory / "val.jsonl")
    if args.shape == "plain":
        train = [to_trl(row) for row in train]
        val = [to_trl(row) for row in val]
    every = [*train, *val]
    if not every:
        print(f"пустой набор: {directory}")
        return 1

    report = Report()
    report.gate("files", True, f"train {len(train)} / val {len(val)} в {directory}")
    if not args.no_check and args.shape == "answer":
        gate_check(report, directory, args.window)
    elif args.shape == "plain":
        report.gate("check", True, "plain: строгие гейты живут в plain_v8.verify и merge_sets")
    elif args.shape == "search":
        # `check` validates the answerer's families and would fail this shape for having none;
        # the searcher's own gates (`audit`, `stop_without_evidence`, the cover rule) run inside
        # the builder, and what is left here is the set-level truth both shapes share.
        report.gate("check", True, "search: гейты строк живут в сборщике (audit)")
    gate_parity(report, every, args.sample)
    gate_thinking(report, every)
    gate_targets(report, train, args.shape)
    gate_repeats(report, train, val, args.shape)
    gate_window(report, every, args.window, args.shape)
    gate_split(report, train, val, args.shape)
    gate_language(report, every, args.sample)
    print()
    show_samples(every, args.shape)
    print()
    return report.dump()


if __name__ == "__main__":
    sys.exit(main())
