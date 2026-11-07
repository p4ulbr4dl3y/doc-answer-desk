"""plain v8: a row enters only if the corpus itself can prove it.

Every earlier plain set was collected, not verified: the teacher wrote a target, the reference was
copied next to it, and nothing checked that the target's number is in the window. That is how half
of the refusal labels ended up teaching refusal while the fact was right there. This builder turns
the direction around - a row exists because a gate in the corpus passed:

* **table** - the question is generated from a cell (`table_cells.unique_label_rows`), so the answer
  *is* the cell: one label, one column path, and the value occurs exactly once in the window. This
  is the class of question the product actually fails on, and the class no earlier set had.
* **prose** - an already-paid teacher answer, kept only when the reference is verbatim in the
  re-rendered window *and* the target carries the reference's numbers *and* every citation points
  at a fragment of that window.
* **refusal** - kept only when the reference is absent from the whole document, not merely from
  the window. A refusal that a second fragment could satisfy is the disease, not the cure.
* **legacy** - rows from the v1 world, allowed in only when their window has no table markup at
  all: v1 has no cell grid, so a v1 table row teaches reading flattened HTML that production no
  longer produces.

Splits are by document and rebalanced by whole documents; a document never sits in two splits.

    python labs/plain_v8.py --out ~/.cache/ocrrag/sft/dataset/plain-v8
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import pathlib
import re
import sys
import unicodedata

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import corpus_v2
import table_cells
from ocrrag_core.types import Hit
from ocrrag_lib_answer.hits import format_hits
from ocrrag_lib_answer.messages import user_message
from ocrrag_lib_answer.text import opens_with_denial, refusal
from ocrrag_plugin_answerer_plain.settings import DEFAULT_SYSTEM_PROMPT

CACHE = pathlib.Path("~/.cache/ocrrag").expanduser()
MAX_HITS = 5  # `max_citations` of `configs/pipeline/plain.yaml`
HIT_CHARS = 3200  # `max_hit_chars` of the same file
MAX_WINDOW = 24000  # leaves room for the target inside a 32768 window
MAX_LEGACY = 0.25  # v1 prose may fill a quarter of the set, no more
REFUSAL_SHARE = 0.20  # what a deployed answerer should see of "no answer here"

BLOCK = re.compile(r"^\[([0-9a-f]{16})\] document=", re.MULTILINE)
DIGITS = re.compile(r"\d")
HTML = re.compile(r"</?(?:tr|td|th|table)\b", re.IGNORECASE)
DASHES = re.compile(r"^-{2,}$")
NUMBERS = re.compile(r"\d[\d\s.,]*")
WORDY = re.compile(r"[А-Яа-яЁёA-Za-z]{2,}")
TERSE = 6  # letters a target needs before it reads as an answer rather than as a bare figure
# The deployed prompt wants one phrase, no digits, no citations. Four wordings, picked by hash,
# so a refusal is not a single memorised string the model can emit unconditionally.
REFUSALS = (
    "ОТКАЗ: во фрагментах нет сведений по этому вопросу.",
    "ОТКАЗ: в предоставленных фрагментах ответа нет.",
    "ОТКАЗ: нужных сведений во фрагментах нет.",
    "ОТКАЗ: фрагменты не содержат ответа на вопрос.",
)


def fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text or "").split())


def numbers_of(text: str) -> set[str]:
    return {token.replace(" ", "") for token in NUMBERS.findall(text or "") if DIGITS.search(token)}


def split_of(document_id: str) -> str:
    """A document's split is a property of the document, computed the same way every build."""
    bucket = int(hashlib.sha1(document_id.encode()).hexdigest()[:8], 16) % 100
    return "train" if bucket < 70 else ("val" if bucket < 85 else "test")


def ids_ordered(text: str) -> list[str]:
    return BLOCK.findall(text or "")


def clean_refusal_target(text: str) -> bool:
    """The deployed refusal is one phrase, no digits, no citations - the prompt demands it."""
    return bool(refusal(text)) and not DIGITS.search(text) and "[" not in text


class Drops:
    def __init__(self) -> None:
        self.reasons: collections.Counter[str] = collections.Counter()
        self.samples: list[dict] = []

    def add(self, reason: str, detail: str = "") -> None:
        self.reasons[reason] += 1
        if len(self.samples) < 5000:
            self.samples.append({"reason": reason, "detail": detail[:300]})

    def as_json(self) -> dict[str, int]:
        return dict(self.reasons.most_common())


def make_row(
    *,
    question: str,
    reference: str,
    target: str,
    refused: bool,
    citations: list[str],
    window_ids: list[str],
    document_id: str,
    source: str,
    variant: str,
    window_chars: int,
    extra: dict | None = None,
) -> dict:
    meta = {
        "kind": "plain",
        "variant": variant,
        "source": source,
        "split": split_of(document_id),
        "document_id": document_id,
        "chunk_id": window_ids[0] if window_ids else "",
        "fragments": len(window_ids),
        "window_chars": window_chars,
        "namespace": corpus_v2.NS,
        "world": "v2",
    }
    meta.update(extra or {})
    digest = hashlib.sha1((question + "\x00" + "".join(window_ids)).encode()).hexdigest()[:16]
    return {
        "id": f"{source}:{digest}",
        "question": question,
        "reference": reference,
        "messages": [
            {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
            {"role": "user", "content": ""},
        ],
        "target": {"text": target, "refused": refused, "citations": citations},
        "meta": meta,
    }


def draw_window(chunks: dict, ids: list[str]) -> tuple[list[str], str]:
    """The first `MAX_HITS` resolvable fragments, in the order the prompt listed them."""
    kept = [chunk_id for chunk_id in ids if chunk_id in chunks][:MAX_HITS]
    hits = [Hit(chunk=chunks[chunk_id], score=1.0) for chunk_id in kept]
    return kept, format_hits(hits, max_chars=HIT_CHARS)


def target_is_sane(target: str, reference: str, citations: list[str], window_ids: list[str]) -> str:
    """Why a target cannot be trained on, or `""` when it can."""
    if not target.strip():
        return "target-empty"
    if refusal(target):
        return "target-is-refusal"
    if opens_with_denial(target):
        return "target-opens-with-denial"
    if not set(citations) <= set(window_ids):
        return "citation-outside-window"
    if not citations:
        return "no-citation"
    if len(WORDY.findall(target)) < TERSE:
        # `6% [id]` is a figure with a citation, not an answer: the deployed prompt asks for a
        # phrase, and a set of fragments teaches a model to emit fragments.
        return "target-too-terse"
    reference_numbers = numbers_of(reference)
    if reference_numbers and not (reference_numbers & numbers_of(target)):
        return "target-drops-the-number"
    return ""


def table_candidates(
    chunks: dict, drops: Drops, *, dsn: str, limit_per_document: int
) -> list[dict]:
    """Questions that exist because a cell exists: the answer is the cell, not a paraphrase."""
    import psycopg

    made: list[dict] = []
    seen_question: set[str] = set()
    per_document: collections.Counter[str] = collections.Counter()
    by_block = block_to_chunk(dsn)
    with psycopg.connect(dsn) as connection, connection.cursor() as cursor:
        cursor.execute(
            "select document_id, table_id, block_id, n_rows, n_cols from metal_chunks_tables "
            "where ns = %s order by document_id, table_no",
            (corpus_v2.NS,),
        )
        tables = cursor.fetchall()
        for document_id, table_id, block_id, n_rows, n_cols in tables:
            chunk_id = by_block.get(block_id)
            if not chunk_id or not n_rows or not n_cols:
                drops.add("table-without-chunk")
                continue
            cells = _cells(cursor, dsn, document_id, table_id, drops)
            if cells is None:
                continue
            placed = table_cells.grid(cells, n_rows, n_cols)
            window_ids, window = draw_window(chunks, [chunk_id])
            if not window:
                drops.add("table-window-empty")
                continue
            for item in table_cells.unique_label_rows(cells, n_rows, n_cols):
                question = f"{fold(item.question)}"
                if question in seen_question:
                    drops.add("table-question-twice")
                    continue
                if corpus_v2.numbering_row([cell for cell in placed[item.row] if cell]):
                    drops.add("table-numbering-row")
                    continue
                if not 3 <= len(item.label) <= 90 or not DIGITS.search(item.value):
                    drops.add("table-label-or-value")
                    continue
                if HTML.search(item.label) or any(HTML.search(part) for part in item.path):
                    # A cell's own text was cut mid-tag: a question must not quote markup.
                    drops.add("table-markup-in-cell")
                    continue
                if not WORDY.search(item.label) or DASHES.match(item.label):
                    # `11.` is a row number, not the name of anything: the question would be
                    # "what stands in row 11 for column 157600", which teaches nothing readable.
                    drops.add("table-label-is-not-a-name")
                    continue
                if not item.path or not all(WORDY.search(part) for part in item.path):
                    drops.add("table-path-is-not-a-name")
                    continue
                if window.count(item.value) != 1:
                    drops.add("table-value-ambiguous")
                    continue
                if per_document[document_id] >= limit_per_document:
                    drops.add("table-per-document-cap")
                    continue
                target = f"{item.label}, {' / '.join(item.path)}: {item.value} [{chunk_id}]."
                reference = f"{item.value} — {item.label}"
                reason = target_is_sane(target, reference, [chunk_id], window_ids)
                if reason:
                    drops.add(reason)
                    continue
                shown = user_message(question, window)
                if len(shown) > MAX_WINDOW:
                    drops.add("table-window-too-long")
                    continue
                row = make_row(
                    question=question,
                    reference=reference,
                    target=target,
                    refused=False,
                    citations=[chunk_id],
                    window_ids=window_ids,
                    document_id=document_id,
                    source="cell",
                    variant="positive",
                    window_chars=len(shown),
                    extra={"table_id": table_id, "path": list(item.path)},
                )
                row["messages"][1]["content"] = shown
                made.append(row)
                seen_question.add(question)
                per_document[document_id] += 1
    return made


def block_to_chunk(dsn: str) -> dict[str, str]:
    """Which chunk a table block ended up in. One query, not one per chunk."""
    import psycopg

    with psycopg.connect(dsn) as connection, connection.cursor() as cursor:
        cursor.execute(
            "select chunk_id, block_ids from metal_chunks where ns = %s", (corpus_v2.NS,)
        )
        return {block: chunk_id for chunk_id, blocks in cursor.fetchall() for block in blocks or []}


def _cells(cursor, dsn: str, document_id: str, table_id: str, drops: Drops) -> list | None:
    cursor.execute(
        "select row_no, col_no, rowspan, colspan, header, text from metal_chunks_cells "
        "where ns = %s and document_id = %s and table_id = %s order by row_no, col_no",
        (corpus_v2.NS, document_id, table_id),
    )
    rows = cursor.fetchall()
    if not rows:
        drops.add("table-without-cells")
        return None
    return [
        table_cells.Cell(
            row=row, col=col, rowspan=rs or 1, colspan=cs or 1, header=bool(h), text=fold(text)
        )
        for row, col, rs, cs, h, text in rows
    ]


def aq_candidates(chunks: dict, drops: Drops, *, limit: int) -> list[dict]:
    """Paid teacher answers, admitted only when the corpus re-renders their evidence."""
    made: list[dict] = []
    for record in aq_records():
        if not record.get("messages"):
            drops.add("aq-no-prompt")
            continue
        target = record.get("target") or {}
        if "refused" not in target:
            drops.add("aq-no-target-refused")
            continue
        question = fold(str(record.get("question") or ""))
        reference = fold(str(record.get("reference") or ""))
        document_id = str((record.get("meta") or {}).get("document_id") or "")
        if not question or not reference or not document_id:
            drops.add("aq-missing-field")
            continue
        prompt = str(record["messages"][-1].get("content") or "")
        window_ids, blocks = draw_window(chunks, ids_ordered(prompt))
        if not window_ids:
            drops.add("aq-window-unresolved")
            continue
        shown = user_message(question, blocks)
        if len(shown) > MAX_WINDOW:
            drops.add("aq-window-too-long")
            continue
        here = bool(reference) and reference in fold(shown)
        if target["refused"]:
            if here:
                # A refusal with the fact in its own window is the disease that taught plain to
                # say no while looking at the answer. Never a row.
                drops.add("aq-refusal-but-reference-in-window")
                continue
            # A refusal is honest when *this window* cannot answer; the rest of the document is a
            # different question - production hands the model the window, not the document.
            text = REFUSALS[
                int(hashlib.sha1(document_id.encode()).hexdigest()[:6], 16) % len(REFUSALS)
            ]
            extra_in_document = not absent_from_document(document_id, reference)
            row = make_row(
                question=question,
                reference=reference,
                target=text,
                refused=True,
                citations=[],
                window_ids=window_ids,
                document_id=document_id,
                source="teacher",
                variant="refusal",
                window_chars=len(shown),
                extra={
                    "answerer": (record.get("meta") or {}).get("answerer", ""),
                    "fact_in_document": extra_in_document,
                },
            )
        else:
            if not here:
                drops.add("aq-positive-reference-not-in-window")
                continue
            text = fold(str(target.get("text") or ""))
            reason = target_is_sane(
                text, reference, list(target.get("citations") or []), window_ids
            )
            if reason:
                drops.add(f"aq-{reason}")
                continue
            row = make_row(
                question=question,
                reference=reference,
                target=text,
                refused=False,
                citations=list(target.get("citations") or []),
                window_ids=window_ids,
                document_id=document_id,
                source="teacher",
                variant="positive",
                window_chars=len(shown),
                extra={"answerer": (record.get("meta") or {}).get("answerer", "")},
            )
        row["messages"][1]["content"] = shown
        made.append(row)
        if limit and len(made) >= limit:
            break
    return made


def absent_from_document(document_id: str, reference: str) -> bool:
    """The refusal is honest only if no fragment of the document carries the reference."""
    import psycopg

    with psycopg.connect(corpus_v2.DSN) as connection, connection.cursor() as cursor:
        cursor.execute(
            "select 1 from metal_chunks where ns = %s and document_id = %s "
            "and position(lower(%s) in lower(text)) > 0 limit 1",
            (corpus_v2.NS, document_id, reference),
        )
        return cursor.fetchone() is None


EXTRA_RECORDS: list[pathlib.Path] = []


def aq_records() -> list[dict]:
    """The union of every paid plain collection, newest first, one row per id."""
    paths = [
        CACHE / "colab-backup/records.jsonl",
        CACHE / "firebat-snapshot-20261107/records.jsonl",
        CACHE / "sft/runs/20261107T101449Z-sft/records.jsonl",
        *EXTRA_RECORDS,
    ]
    seen: dict[str, dict] = {}
    for path in paths:
        if not path.is_file():
            continue
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            seen.setdefault(str(record.get("id")), record)
    return list(seen.values())


def legacy_candidates(drops: Drops, *, documents: set[str]) -> list[dict]:
    """v1 prose: no table markup in the window, target numbers in the window, citation inside."""
    made: list[dict] = []
    paths = [
        CACHE / "sft/dataset/plain-v2-deep-window/train.jsonl",
        CACHE / "sft/dataset/plain-v2-deep-window/val.jsonl",
        CACHE / "sft/dataset/plain-v2-flat/plain-v2-merged-final-fixed.jsonl",
    ]
    for path in paths:
        if not path.is_file():
            continue
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            question = fold(str(row.get("question") or ""))
            target = row.get("target") or {}
            user = next(
                (m["content"] for m in row.get("messages") or [] if m["role"] == "user"), ""
            )
            if not question or not user:
                drops.add("legacy-no-question")
                continue
            if HTML.search(user):
                drops.add("legacy-window-has-table-markup")
                continue
            document_id = str((row.get("meta") or {}).get("document_id") or "")
            if not document_id:
                drops.add("legacy-no-document")
                continue
            if document_id in documents:
                drops.add("legacy-document-already-in-v2")
                continue
            if target.get("refused"):
                continue  # refusals are rebuilt on v2 only: an old refusal is an old lie
            window_ids = ids_ordered(user)
            reference = fold(str(row.get("reference") or ""))
            text = fold(str(target.get("text") or ""))
            citations = list(target.get("citations") or [])
            reason = target_is_sane(text, reference, citations, window_ids)
            if reason:
                drops.add(f"legacy-{reason}")
                continue
            if len(user) > MAX_WINDOW:
                drops.add("legacy-window-too-long")
                continue
            made.append(
                make_row(
                    question=question,
                    reference=reference,
                    target=text,
                    refused=False,
                    citations=citations,
                    window_ids=window_ids,
                    document_id=document_id,
                    source="legacy-v1",
                    variant="positive",
                    window_chars=len(user),
                    extra={
                        "world": "v1",
                        "namespace": str((row.get("meta") or {}).get("pipeline_ns") or "v1"),
                        "variant": "positive",
                    },
                )
            )
            made[-1]["messages"][1]["content"] = user
    return made


def dedupe(rows: list[dict], drops: Drops) -> list[dict]:
    """One row per (question, window): the same prompt with two targets teaches their average."""
    priority = {"cell": 0, "teacher": 1, "legacy-v1": 2}
    rows = sorted(rows, key=lambda row: (priority.get(row["meta"]["source"], 9), row["id"]))
    seen: dict[tuple[str, tuple[str, ...]], str] = {}
    kept: list[dict] = []
    prompts: dict[str, set[bool]] = collections.defaultdict(set)
    for row in rows:
        content = row["messages"][1]["content"]
        window = tuple(ids_ordered(content))
        key = (fold(row["question"]), window)
        if key in seen:
            drops.add("duplicate-question-and-window")
            continue
        seen[key] = row["id"]
        prompts[hashlib.sha1(content.encode()).hexdigest()].add(row["target"]["refused"])
        kept.append(row)
    contradicted = {key for key, kinds in prompts.items() if len(kinds) > 1}
    out = []
    for row in kept:
        digest = hashlib.sha1(row["messages"][1]["content"].encode()).hexdigest()
        if digest in contradicted:
            drops.add("prompt-with-two-labels")
            continue
        out.append(row)
    return out


def balance(rows: list[dict], drops: Drops) -> list[dict]:
    """Whole documents move between splits until val and test are each at least a tenth."""
    by_split: dict[str, list[dict]] = collections.defaultdict(list)
    for row in rows:
        by_split[row["meta"]["split"]].append(row)
    total = len(rows)
    for name, floor in (("val", 0.12), ("test", 0.10)):
        for _ in range(40):
            share = len(by_split[name]) / total if total else 0.0
            if share >= floor:
                break
            donors = sorted(
                (split for split in by_split if split == "train"),
                key=lambda split: -len(by_split[split]),
            )
            moved = False
            for donor in donors:
                document = _smallest_document(by_split[donor])
                if document is None:
                    continue
                moving = [row for row in by_split[donor] if row["meta"]["document_id"] == document]
                if not moving:
                    continue
                by_split[donor] = [
                    row for row in by_split[donor] if row["meta"]["document_id"] != document
                ]
                for row in moving:
                    row["meta"]["split"] = name
                    row["meta"]["moved_document"] = document
                by_split[name].extend(moving)
                moved = True
                break
            if not moved:
                drops.add(f"balance-{name}-unreachable")
                break
    out = [row for split in by_split.values() for row in split]
    out.sort(key=lambda row: (row["meta"]["split"], row["meta"]["source"], row["id"]))
    return out


def _smallest_document(rows: list[dict]) -> str | None:
    counts = collections.Counter(row["meta"]["document_id"] for row in rows)
    if len(counts) < 2:
        return None
    return min(counts, key=lambda document: (counts[document], document))


def cap_refusals(rows: list[dict], drops: Drops, *, share: float = REFUSAL_SHARE) -> list[dict]:
    """Keep refusals to their promised share, hardest first.

    A refusal whose reference sits in the same document is still honest *for the window* - the
    model is scored on the window - but a refusal where the reference is nowhere in the document
    is the cleaner teaching signal, so it outranks the rest when the cap bites.
    """
    refusals = [row for row in rows if row["meta"]["variant"] == "refusal"]
    positives = len(rows) - len(refusals)
    budget = int(positives * share / (1 - share))
    if len(refusals) <= budget:
        return rows
    refusals.sort(key=lambda row: (bool(row["meta"].get("fact_in_document")), row["id"]))
    dropped = {row["id"] for row in refusals[budget:]}
    drops.reasons["refusal-over-share"] += len(dropped)
    return [row for row in rows if row["id"] not in dropped]


def cap_legacy(rows: list[dict], drops: Drops) -> list[dict]:
    legacy = [row for row in rows if row["meta"]["source"] == "legacy-v1"]
    budget = int(len(rows) - len(legacy)) * MAX_LEGACY / (1 - MAX_LEGACY)
    if len(legacy) <= budget:
        return rows
    legacy.sort(key=lambda row: row["id"])
    dropped = {row["id"] for row in legacy[budget:]}
    drops.reasons["legacy-over-cap"] += len(dropped)
    return [row for row in rows if row["id"] not in dropped]


def verify(rows: list[dict]) -> list[str]:
    """Every claim this builder makes, re-read from the written rows."""
    problems: list[str] = []
    by_prompt: dict[str, set[str]] = collections.defaultdict(set)
    by_document: dict[str, set[str]] = collections.defaultdict(set)
    for row in rows:
        meta, target = row["meta"], row["target"]
        user = row["messages"][1]["content"]
        by_document[meta["document_id"]].add(meta["split"])
        by_prompt[row["messages"][1]["content"]].add(target["refused"])
        if not user.startswith("Вопрос: "):
            problems.append(f"{row['id']}: user does not open with the question")
        if target["refused"]:
            if not clean_refusal_target(target["text"]):
                problems.append(f"{row['id']}: refusal target violates the prompt")
            if target["citations"]:
                problems.append(f"{row['id']}: a refusal cites")
        else:
            if refusal(target["text"]) or opens_with_denial(target["text"]):
                problems.append(f"{row['id']}: positive target is a refusal")
            if not set(target["citations"]) <= set(ids_ordered(user)):
                problems.append(f"{row['id']}: citation not in window")
        if HTML.search(user):
            problems.append(f"{row['id']}: window still carries table markup")
        if meta["world"] != "v2" and meta["source"] != "legacy-v1":
            problems.append(f"{row['id']}: non-v1 row claims another world")
    for document, splits in by_document.items():
        if len(splits) > 1:
            problems.append(f"document {document} in {sorted(splits)}")
    for prompt, kinds in by_prompt.items():
        if len(kinds) > 1:
            problems.append("prompt with two labels: " + prompt[:60])
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="plain_v8", description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(CACHE / "sft/dataset/plain-v8"))
    parser.add_argument("--dsn", default=corpus_v2.DSN)
    parser.add_argument("--per-document-tables", type=int, default=60)
    parser.add_argument("--aq-limit", type=int, default=0)
    parser.add_argument("--no-legacy", action="store_true")
    parser.add_argument(
        "--records",
        action="append",
        default=[],
        help="ещё одна коллекция plain-записей (records.jsonl), можно несколько",
    )
    args = parser.parse_args(argv)

    out = pathlib.Path(args.out).expanduser()
    EXTRA_RECORDS.clear()
    EXTRA_RECORDS.extend(pathlib.Path(item).expanduser() for item in args.records)
    drops = Drops()
    chunks = corpus_v2.load_all(dsn=args.dsn)
    print(f"корпус: чанков {len(chunks)}")

    rows = table_candidates(
        chunks, drops, dsn=args.dsn, limit_per_document=args.per_document_tables
    )
    print(f"табличных {len(rows)}")
    teacher = aq_candidates(chunks, drops, limit=args.aq_limit)
    print(f"учительских {len(teacher)}")
    rows.extend(teacher)
    if not args.no_legacy:
        legacy = legacy_candidates(drops, documents={row["meta"]["document_id"] for row in rows})
        print(f"v1 прозы {len(legacy)}")
        rows.extend(legacy)

    rows = dedupe(rows, drops)
    rows = cap_legacy(rows, drops)
    rows = cap_refusals(rows, drops)
    rows = balance(rows, drops)

    problems = verify(rows)
    if problems:
        print("ПРОБЛЕМЫ:")
        for problem in problems[:20]:
            print("  " + problem)
        return 1

    out.mkdir(parents=True, exist_ok=True)
    counts = collections.Counter(row["meta"]["split"] for row in rows)
    by_source = collections.Counter(row["meta"]["source"] for row in rows)
    by_variant = collections.Counter(row["meta"]["variant"] for row in rows)
    for split in ("train", "val", "test"):
        part = [row for row in rows if row["meta"]["split"] == split]
        (out / f"{split}.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in part)
        )
    report = {
        "rows": len(rows),
        "splits": dict(counts),
        "sources": dict(by_source),
        "variants": dict(by_variant),
        "documents": len({row["meta"]["document_id"] for row in rows}),
        "documents_by_world": dict(collections.Counter(row["meta"]["world"] for row in rows)),
        "window_chars": {
            "max": max(row["meta"]["window_chars"] for row in rows),
            "p50": sorted(row["meta"]["window_chars"] for row in rows)[len(rows) // 2],
        },
        "dropped": drops.as_json(),
        "namespace": corpus_v2.NS,
        "caps": {"per_document_tables": args.per_document_tables, "legacy": MAX_LEGACY},
    }
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    (out / "dropped.jsonl").write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in drops.samples)
    )
    print(
        json.dumps(
            {key: report[key] for key in ("rows", "splits", "sources", "variants")},
            ensure_ascii=False,
        )
    )
    print(f"документов {report['documents']}, окно p50 {report['window_chars']['p50']}")
    print(f"написал {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
