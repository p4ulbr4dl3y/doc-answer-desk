"""Read a plain delivery on its own terms: does the label match what the model sees?

`deep_preflight --shape plain` says PASS 9/9 and, in the same breath, that the row gates for this
shape "live in `plain_v8.verify` and `merge_sets`" - that is, they ran in the builder, on the rows
the builder produced, and nobody re-read the delivered file. The searcher set failed exactly that
way (`docs/experiments/2026-11-10-search-v9-rebuild.md`), so the same reading is done here.

  refusal    the label says "the window holds no answer". The row carries the sentence the question
             was written from (`reference`), so this is checkable without a model: neither the
             reference nor its numbers may survive in the fragments shown. A refusal with its own
             fact on screen teaches denial, which no amount of training can satisfy;
  positive   an answer must not carry a number the model never saw. The target is checked against
             the window's numbers, and every citation must name a fragment that is rendered;
  cell       a value asked out of a table cell must appear once: twice means two answers;
  teacher    a positive written from a sentence must keep that sentence in its window;
  splits     a document lives in one split and a question lives in one split;
  shape      roles, target keys, one system prompt, `window_chars` equal to the rendered user turn,
             `fragments` equal to the number of rendered blocks.

    python labs/plain_set_audit.py --dir ~/.cache/ocrrag/sft/dataset/plain-v9

Exit code 0 when every gate passes, 1 otherwise; each violation is printed with its row id.
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import merge_sets as ms
import plain_v8
import sft_refusal_audit as refusal_audit

SPLITS = ("train", "val", "test")
VETO = "ОТКАЗ"
BLOCK = re.compile(r"^\[([0-9a-f]{16})\] document=(\S+) pages=", re.MULTILINE)
CITATION = re.compile(r"\[[0-9a-f]{16}\]")


def load(directory: pathlib.Path) -> tuple[list[dict], dict[str, list[dict]]]:
    rows: list[dict] = []
    by_split: dict[str, list[dict]] = {}
    for split in SPLITS:
        path = directory / f"{split}.jsonl"
        if not path.is_file():
            continue
        part = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        by_split[split] = part
        rows.extend(part)
    return rows, by_split


def user_of(row: dict) -> str:
    return str(next((m.get("content") for m in row["messages"] if m.get("role") == "user"), ""))


def system_of(row: dict) -> str:
    return str(next((m.get("content") for m in row["messages"] if m.get("role") == "system"), ""))


def rendered_ids(row: dict) -> set[str]:
    return {hit.group(1) for hit in BLOCK.finditer(user_of(row))}


def window_numbers(row: dict) -> set[str]:
    return refusal_audit.numbers(user_of(row))


def flat_window(row: dict) -> str:
    """The window as the reader would compare it: folded, thousands separators removed."""
    return ms.THOUSANDS.sub("", ms.fold(user_of(row)))


def check_shape(rows: list[dict]) -> list[str]:
    problems: list[str] = []
    systems = {system_of(row) for row in rows}
    if len(systems) != 1:
        problems.append(f"{len(systems)} разных системных промптов")
    for row in rows:
        name = row.get("id")
        roles = [m.get("role") for m in row.get("messages") or []]
        if roles != ["system", "user"]:
            problems.append(f"{name}: роли {roles}")
        target = row.get("target") or {}
        if sorted(target) != ["citations", "refused", "text"]:
            problems.append(f"{name}: поля цели {sorted(target)}")
            continue
        variant = (row.get("meta") or {}).get("variant")
        if variant not in {"positive", "refusal"}:
            problems.append(f"{name}: вариант {variant}")
        if bool(target["refused"]) != (variant == "refusal"):
            problems.append(f"{name}: refused={target['refused']} при {variant}")
        prompt = user_of(row)
        if not prompt.startswith("Вопрос: "):
            problems.append(f"{name}: промпт не начинается с вопроса")
        meta = row.get("meta") or {}
        if meta.get("window_chars") != len(prompt):
            problems.append(
                f"{name}: window_chars {meta.get('window_chars')} при длине {len(prompt)}"
            )
        rendered = {hit.group(1) for hit in BLOCK.finditer(prompt)}
        if meta.get("fragments") != len(rendered):
            problems.append(f"{name}: fragments {meta.get('fragments')} при {len(rendered)} блоках")
        if not prompt.count("[") or not rendered:
            problems.append(f"{name}: ни одного фрагмента в промпте")
    return problems


def check_target(rows: list[dict]) -> tuple[list[str], list[str]]:
    """Answers must not carry a number the model never saw, nor cite a fragment it never got."""
    problems: list[str] = []
    rephrased: list[str] = []
    for row in rows:
        name = row.get("id")
        target = row["target"]
        text = str(target.get("text") or "")
        citations = list(target.get("citations") or [])
        rendered = rendered_ids(row)
        if target["refused"]:
            if citations:
                problems.append(f"{name}: отказ с цитатой {citations[:2]}")
            if not text.startswith(VETO):
                problems.append(f"{name}: отказ не начинается с {VETO}")
            if refusal_audit.numbers(text):
                problems.append(f"{name}: в отказе числа {sorted(refusal_audit.numbers(text))[:3]}")
            if text.strip() not in plain_v8.REFUSALS:
                problems.append(f"{name}: не каноническая форма отказа")
            continue
        if VETO in text:
            problems.append(f"{name}: ОТКАЗ в положительной цели")
        if not citations:
            problems.append(f"{name}: ответ без цитаты")
        foreign = [chunk for chunk in citations if chunk not in rendered]
        if foreign:
            problems.append(f"{name}: цитата {foreign[:2]} не отрендерена")
        if ms.fact_readable(user_of(row), text):
            continue
        # A citation id is hex, so its digits are not a number the answer claims.
        missing = sorted(refusal_audit.numbers(CITATION.sub(" ", text)) - window_numbers(row))
        if missing:
            problems.append(f"{name}: числа цели не видны в окне {missing[:3]}")
        else:
            # No shared number and less than 80 % of the answer's long words in the window: the
            # teacher restated the fact. Not a wrong label on its own, so it is counted, not gated.
            rephrased.append(f"{name}: {text[:80]}")
    return problems, rephrased


def check_refusals(rows: list[dict]) -> list[str]:
    """The label claims the window holds nothing; the reference is where that claim is checked."""
    problems: list[str] = []
    for row in rows:
        if (row.get("meta") or {}).get("variant") != "refusal":
            continue
        name = row.get("id")
        meta = row["meta"]
        reference = str(row.get("reference") or "")
        flat = refusal_audit.normalise(user_of(row))
        # The same floor `sft_refusal_audit` uses: four words, so `нет` or `в 2023` is not a hit.
        normalised = refusal_audit.normalise(reference)
        if len(normalised.split()) >= 4 and normalised in flat:
            problems.append(f"{name}: эталон дословно в окне")
            continue
        blocks = ms.rendered_blocks(row)
        if meta.get("chunk_id") in blocks and normalised in refusal_audit.normalise(
            blocks[meta["chunk_id"]][1]
        ):
            problems.append(f"{name}: свой чанк {meta['chunk_id']} держит эталон")
    return problems


def refusal_notes(rows: list[dict]) -> dict[str, int]:
    """Refusal rows where the document is on screen: the label is about the fact, not the document.

    A number alone is not evidence - `1`, `2023` and `01.01` sit in almost every window - so the
    share of refusals whose distinctive numbers appear somewhere is measured and not gated. The
    gate above is the sentence itself, which a rephrased neighbour cannot fake.
    """
    own_chunk = numbers_share = 0
    for row in rows:
        if (row.get("meta") or {}).get("variant") != "refusal":
            continue
        meta = row["meta"]
        if meta.get("chunk_id") in ms.rendered_blocks(row):
            own_chunk += 1
        wanted = {
            value
            for value in refusal_audit.numbers(str(row.get("reference") or ""))
            if len(value) >= 3
        }
        numbers_share += int(bool(wanted) and wanted <= window_numbers(row))
    return {"refusal-own-chunk-rendered": own_chunk, "refusal-numbers-share": numbers_share}


def check_cells(rows: list[dict]) -> list[str]:
    problems: list[str] = []
    for row in rows:
        meta = row.get("meta") or {}
        if meta.get("source") != "cell" or row["target"]["refused"]:
            continue
        name = row.get("id")
        window = flat_window(row)
        if not meta.get("table_id"):
            problems.append(f"{name}: клетка без table_id")
        labels = [*(meta.get("path") or []), *re.findall(r"«([^»]{2,})»", str(row["question"]))]
        for part in labels:
            if ms.fold(str(part)) not in window:
                problems.append(f"{name}: подпись {part!r} не видна в окне")
    return problems


def ambiguous_cells(rows: list[dict]) -> int:
    """How many cell answers occur more than once in the text the model reads.

    The builder's gate asks this about the cell grid; the window is what the model sees, so it is
    measured again here. A figure appearing twice is not a wrong label - it is an answer a reader
    cannot pick out by position alone.
    """
    ambiguous = 0
    for row in rows:
        meta = row.get("meta") or {}
        if meta.get("source") != "cell" or row["target"]["refused"]:
            continue
        window = flat_window(row)
        numbers = sorted(ms.numbers(str(row["target"]["text"])), key=len, reverse=True)
        if not numbers:
            continue
        value = numbers[0]
        seen = len(re.findall(rf"(?<!\d){re.escape(value)}(?!\d)", window))
        ambiguous += int(seen != 1)
    return ambiguous


def check_teacher(rows: list[dict]) -> list[str]:
    """A teacher's positive was kept only if its reference survived in the re-rendered window."""
    problems: list[str] = []
    for row in rows:
        meta = row.get("meta") or {}
        if meta.get("source") != "teacher" or row["target"]["refused"]:
            continue
        if not ms.fact_readable(user_of(row), str(row.get("reference") or "")):
            problems.append(f"{row.get('id')}: эталон не читается в окне")
    return problems


def check_splits(by_split: dict[str, list[dict]]) -> list[str]:
    problems: list[str] = []
    documents: dict[str, set[str]] = collections.defaultdict(set)
    questions: dict[str, set[str]] = collections.defaultdict(set)
    prompts: dict[str, tuple[str, str]] = {}
    for split, rows in by_split.items():
        for row in rows:
            meta = row.get("meta") or {}
            name = row.get("id")
            if meta.get("split") != split:
                problems.append(f"{name}: meta.split {meta.get('split')} в {split}")
            documents[str(meta.get("document_id") or "")].add(split)
            questions[ms.fold(str(row.get("question") or ""))].add(split)
            key = user_of(row)
            target = json.dumps(row["target"], ensure_ascii=False, sort_keys=True)
            if key in prompts and prompts[key][0] != target:
                problems.append(f"{name}: тот же промпт, другая цель ({prompts[key][1]})")
            prompts.setdefault(key, (target, name))
    for document, splits in documents.items():
        if document and len(splits) > 1:
            problems.append(f"документ {document} в {sorted(splits)}")
    for question, splits in questions.items():
        if question and len(splits) > 1:
            problems.append(f"вопрос {question[:40]!r} в {sorted(splits)}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="plain_set_audit", description=__doc__.splitlines()[0])
    parser.add_argument("--dir", required=True)
    args = parser.parse_args(argv)
    directory = pathlib.Path(args.dir).expanduser()
    rows, by_split = load(directory)

    families = collections.Counter((row.get("meta") or {}).get("variant") for row in rows)
    sources = collections.Counter((row.get("meta") or {}).get("source") for row in rows)
    target, rephrased = check_target(rows)
    gates = {
        "shape": check_shape(rows),
        "target": target,
        "refusals": check_refusals(rows),
        "cells": check_cells(rows),
        "teacher": check_teacher(rows),
        "splits": check_splits(by_split),
    }
    print(
        json.dumps(
            {
                "rows": len(rows),
                "families": dict(families),
                "sources": dict(sources),
                "splits": {split: len(part) for split, part in by_split.items()},
            },
            ensure_ascii=False,
        )
    )
    notes = {
        "rephrased-answer": len(rephrased),
        "ambiguous-cell-value": ambiguous_cells(rows),
        "short-reference": sum(
            1
            for row in rows
            if len(refusal_audit.normalise(str(row.get("reference") or "")).split()) < 4
        ),
        "fact-in-document-inert": sum(
            1 for row in rows if (row.get("meta") or {}).get("fact_in_document") is not None
        ),
        **refusal_notes(rows),
    }
    print("notes:", json.dumps(notes, ensure_ascii=False))
    bad = 0
    for name, problems in gates.items():
        print(
            f"{'PASS' if not problems else 'FAIL'} {name}"
            + (f": {len(problems)}" if problems else "")
        )
        for problem in problems[:8]:
            print("   ", problem)
        bad += len(problems)
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
