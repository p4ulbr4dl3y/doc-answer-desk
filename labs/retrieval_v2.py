"""Build the retrieval-v2 golden set: structural harvesters for the hard half.

Why a second generation. v1 was drafted from "target blocks spread over pages" and came out
easy - 7 of 200 answerable rows (3.5%) had their gold outside the dense top-40, against a DoD
of 25% - and paraphrase did not create difficulty either (0 of 24 rewrites). The lesson was
that difficulty comes from *structure*, not from wording: a row deep inside a table that the
chunker splits, a row whose header lives in the previous chunk or on the previous page, a
table where every row looks alike to an encoder.

This module harvests exactly those places from the recorded corpus, quotes the parsed block
verbatim (never retyped), and leaves the easy half to `--packets` (agents draft from pages)
and `refusals` to near-miss rules that are verified against the whole corpus.

    # what the corpus offers, per family (no network, no embeddings)
    uv run python labs/retrieval_v2.py harvest --out /tmp/retrieval-v2/candidates.jsonl

    # verbatim / schema / duplicate checks (same rules as v1, see labs/golden_check.py)
    uv run python labs/retrieval_v2.py check --rows '/tmp/retrieval-v2/candidates.jsonl' \
        --out /tmp/retrieval-v2/accepted.jsonl

    # dense and lexical rank of every row's own gold chunk (needs the stand, see configs/)
    uv run python labs/golden_rank.py --spec configs/experiments/retrieval-v2/dense-rerank.yaml \
        --corpus ~/work/corpus/distill-ocr/full100/runs/uocr2-q4km-ru-20261028/ru-q4km/pages \
        --rows /tmp/retrieval-v2/accepted.jsonl --out /tmp/retrieval-v2/ranks.json

    # quotas, page-disjoint dev/heldout, ids, sidecar labels
    uv run python labs/retrieval_v2.py select --rows /tmp/retrieval-v2/accepted.jsonl \
        --ranks /tmp/retrieval-v2/ranks.json --out data/golden/distill-full100-v2.jsonl \
        --labels data/golden/distill-full100-v2.labels.json
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from hashlib import sha1
from pathlib import Path
from typing import Any

import anyio

sys.path.insert(0, str(Path(__file__).parent))

from corpus_io import read_corpus
from golden_check import Corpus, check_row
from ocrrag_core import Pipeline
from ocrrag_eval import build_registry, ingest_corpus, load_corpus
from ocrrag_eval.dataset import load_dataset, resolve_evidence
from ocrrag_eval.runner import load_spec_with_overrides

DEFAULT_CORPUS = (
    Path.home() / "work/corpus/distill-ocr/full100/runs/uocr2-q4km-ru-20261028/ru-q4km/pages"
)
DEFAULT_TOKENIZER = Path.home() / "models/gguf/tokenizer-giga.json"
DEFAULT_SPEC = Path("configs/experiments/smoke-replay.yaml")
SEED = 20261110

ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
CELL = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S | re.I)
HEADER_CELL = re.compile(r"<th[^>]*>(.*?)</th>", re.S | re.I)
CAPTION = re.compile(r"<caption[^>]*>(.*?)</caption>", re.S | re.I)
TAG = re.compile(r"<[^>]+>")
SPACE = re.compile(r"\s+")
WORDY = re.compile(r"[А-Яа-яЁёA-Za-z]{2,}")
NUMBER = re.compile(r"\d")
ITEM = re.compile(r"^\s*(\d{1,3})[.)]\s+(.{15,})$", re.M)
SENTENCE_END = re.compile(r"[.!?](?=\s|$)")

# Question shapes. Variety matters: a set where every row reads like the same template turns
# the bootstrap into a measurement of one phrasing.
TABLE_WITH_HEADER = (
    "Какое значение показателя «{header}» указано для «{label}»?",
    "Какой показатель «{header}» соответствует «{label}»?",
    "Что указано для «{label}» по показателю «{header}»?",
    "Какое значение имеет «{header}» для «{label}»?",
)
TABLE_NO_HEADER = (
    "Какое значение указано для «{label}»?",
    "Что соответствует «{label}»?",
    "Какое число указано для «{label}»?",
)
NUMBER_NO_HEADER = (
    "Какое число указано для «{label}»?",
    "Какое числовое значение соответствует «{label}»?",
)
LIST_ITEM = (
    "Что предусмотрено пунктом {number} перечня?",
    "Какие требования установлены пунктом {number}?",
    "Что указано в пункте {number} списка?",
)
SENTENCE_START = (
    "Какое значение приведено в начале фрагмента, где говорится о «{label}»?",
    "Что указано в предложении о «{label}»?",
)
TABLE = re.compile(r"<table[^>]*>(.*?)</table>", re.S | re.I)
TABLE_CAPTION = (
    "В таблице «{caption}» какое значение указано в графе «{header}» для «{label}»?",
    "Что указано в графе «{header}» таблицы «{caption}» напротив «{label}»?",
)
GENERIC_HEADER = ("№", "n ", "п/п")
# A row number ("5.") is not an answer to "what is written next to X": it identifies the row,
# and the header that would name it is exactly the column we refuse to ask about.
ROW_NUMBER = re.compile(r"^\d{1,4}[.)]?$")
# Columns that sound like a real table but are absent from most documents. A refusal row
# takes a label that does exist and asks for one of them: the premise is plausible, the
# answer is nowhere in the document.
REFUSAL_COLUMNS = (
    "за счёт средств местного бюджета",
    "за счёт внебюджетных источников",
    "в разрезе муниципальных образований",
    "по кварталам",
    "численность работников",
    "площадь земельного участка",
    "кадастровый номер",
    "ответственный исполнитель",
    "сроки реализации",
)


def squash(text: str) -> str:
    return SPACE.sub(" ", text).strip()


def strip_tags(text: str) -> str:
    return squash(TAG.sub(" ", text))


def pick(options: tuple[str, ...], key: str) -> str:
    """Deterministic variety: the same row always gets the same template."""
    return options[int(sha1(key.encode()).hexdigest(), 16) % len(options)]


def cells(row: str) -> list[str]:
    return [strip_tags(cell) for cell in CELL.findall(row)]


def doc_title(chunks: list[Any]) -> str:
    """The shortest early line that reads like a document title."""
    for chunk in chunks[:2]:
        for line in chunk.text.splitlines():
            line = squash(line)
            if 20 <= len(line) <= 120 and len(WORDY.findall(line)) >= 3 and "<" not in line:
                return line.rstrip(":").strip()
    return ""


def label_of(row_cells: list[str]) -> tuple[int, str] | None:
    """The most informative text cell: the row's own name, not its key and not its value."""
    best: tuple[int, str] | None = None
    for index, cell in enumerate(row_cells):
        if len(WORDY.findall(cell)) < 2 or len(cell) < 12:
            continue
        if best is None or len(cell) > len(best[1]):
            best = (index, cell)
    return best


def value_of(row_cells: list[str], label_index: int) -> tuple[int, str] | None:
    """A short cell that could be an answer: numeric, a date, a code, a short phrase."""
    for index, cell in enumerate(row_cells):
        if index == label_index or not cell:
            continue
        if len(cell) <= 24 and (NUMBER.search(cell) or len(WORDY.findall(cell)) <= 2):
            return index, cell
    return None


def trim(text: str, limit: int = 160) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut + "…"


def _table_rows(block: str) -> list[str]:
    return [match.group(1) for match in ROW.finditer(block)]


def _looks_like_header(first: list[str], width: int, rows: list[str]) -> bool:
    """A header row is short, word-only and the same width as the row below it.

    Most corpus tables use `<td>` for headers, so the tag cannot decide. Requiring no digits
    at all is conservative on purpose: a missed header costs one row, a data row mistaken for
    a header would make every question about the table wrong.
    """
    if len(first) != width or width < 2 or len(rows) < 2:
        return False
    if any(NUMBER.search(cell) for cell in first):
        return False
    if any(len(cell) > 80 for cell in first):
        return False
    return len(cells(rows[1])) == width


def _caption_before(text: str, start: int) -> str:
    lines = [line.strip() for line in text[:start].splitlines() if line.strip()]
    if not lines:
        return ""
    caption = strip_tags(lines[-1])
    if not (10 <= len(caption) <= 160) or len(WORDY.findall(caption)) < 2:
        return ""
    return caption


def _header_title(header: list[str], index: int) -> str:
    if index >= len(header):
        return ""
    title = squash(header[index])
    if not title or title.casefold().startswith(GENERIC_HEADER):
        return ""
    return title


def _answer_candidates(row_cells: list[str], header: list[str]) -> list[tuple[float, int, str]]:
    """Cells that can be an answer, best first: a number under a named column beats a row id."""
    found: list[tuple[float, int, str]] = []
    for index, cell in enumerate(row_cells):
        if index == 0:
            # Column zero is the row's name. Asking a table for its own header column is either
            # tautological or, in a wide table, a question about a column header as if it were
            # a row label.
            continue
        if not cell or len(cell) > 40 or cell in {"-", "—", "…"}:
            continue
        numbers = NUMBER.findall(cell)
        if not numbers and not (1 <= len(WORDY.findall(cell)) <= 2 and len(cell) >= 3):
            continue
        title = header[index] if index < len(header) else ""
        if title and squash(title) == cell:
            continue
        if title.casefold().startswith(("№", "n ")):
            # The row-number column names the row, not a value in it.
            continue
        if ROW_NUMBER.match(cell) and len(NUMBER.findall(cell)) == 1:
            continue
        generic = not title or title.casefold().startswith(GENERIC_HEADER)
        score = (0.0 if generic else 3.0) + (2.0 if numbers else 0.0)
        if len(numbers) > 1:
            score -= 1.0
        if 2 <= len(cell) <= 25:
            score += 1.0
        found.append((score, index, cell))
    found.sort(key=lambda item: (-item[0], item[1]))
    return found


def _label_cell(row_cells: list[str], header: list[str], answer: int) -> tuple[int, str] | None:
    """The row's own name, which is the first column or nothing.

    Picking the longest text cell instead let a column header in a wide table become the "row
    label", and the question then asked for another column as if it were the row's name.
    """
    if not row_cells or answer == 0:
        return None
    cell = row_cells[0]
    if len(cell) < 6 or not WORDY.search(cell) or ROW_NUMBER.match(cell):
        return None
    if len(header) and squash(cell) == squash(header[0]):
        return None
    if cell.casefold() in {"показатель", "наименование", "итого", "всего"}:
        return None
    return 0, cell


def harvest_tables(
    chunks: list[Any], doc: str, title: str, page_count: int, per_doc: int = 12
) -> list[dict[str, Any]]:
    """Rows from real `<table>` markup, with the header borrowed from the chunk that held it.

    The chunker does not repeat the header when a table continues into the next chunk: the
    continuation starts with `<table><tr>` and its first row is already data. That is the
    point of `table_header_split` - the row and the column name that makes it answerable sit
    in different chunks, so the encoder sees a row of bare values. A header is borrowed only
    when the column count matches, and every row is checked against the header width before a
    question is built, so rowspan/colspan tables are skipped instead of guessed.
    """
    found: list[dict[str, Any]] = []
    per_family: collections.Counter[str] = collections.Counter()
    seen: set[tuple[str, str]] = set()
    seen_queries: set[str] = set()
    header: list[str] = []
    header_width = 0
    header_chunk = -1
    caption = ""
    # A label repeated in the document cannot carry a question: the retriever may return the
    # other occurrence, and the row would be scored wrong for being right.
    flat = squash(" ".join(strip_tags(chunk.text) for chunk in chunks)).casefold()

    for chunk in chunks:
        if "<table" not in chunk.text.lower():
            header, header_width, header_chunk, caption = [], 0, -1, ""
            continue
        for match in TABLE.finditer(chunk.text):
            block = match.group(1)
            rows = _table_rows(block)
            if len(rows) < 2:
                continue
            cell_rows = [cells(row) for row in rows]
            width = collections.Counter(len(item) for item in cell_rows).most_common(1)[0][0]
            if width < 2:
                continue
            block_caption = _caption_before(chunk.text, match.start())
            first = cell_rows[0]
            has_header = "<th" in block.lower() or _looks_like_header(first, width, rows)
            if has_header:
                header = first
                header_width = width
                header_chunk = chunk.order
                caption = block_caption or caption
                data_rows = rows[1:]
            else:
                data_rows = rows
                if width != header_width or not header or header_chunk == chunk.order:
                    # A header seen earlier in this same chunk belongs to a different table:
                    # borrowing it here would pair this row with the wrong column names.
                    header, header_width, header_chunk = [], 0, -1
                    caption = block_caption or ""
                elif block_caption and not caption:
                    caption = block_caption
            if len(data_rows) < 2:
                continue
            row_cells_all = [cells(row) for row in data_rows]
            shapes = [
                tuple(NUMBER.search(cell) is not None for cell in item) for item in row_cells_all
            ]
            for row, row_cells, shape in zip(data_rows, row_cells_all, shapes, strict=True):
                if "<th" in row.lower():
                    # A subheader inside the table: it names columns, not a value.
                    continue
                if len(row_cells) != width:
                    # A rowspan/colspan row: cells no longer line up with the header, and a
                    # question built on a guessed column would be wrong more often than hard.
                    continue
                if header and row_cells == header:
                    continue
                for _score, answer_index, answer in _answer_candidates(row_cells, header):
                    picked = _label_cell(row_cells, header, answer_index)
                    if picked is None:
                        continue
                    _label_index, label = picked
                    if len(label) < 6 or len(label) > 160:
                        continue
                    if answer in label or label in answer:
                        continue
                    if flat.count(label.casefold()) != 1:
                        continue
                    title_text = _header_title(header, answer_index)
                    previous = bool(header) and header_chunk >= 0 and header_chunk != chunk.order
                    key = f"{doc}:{chunk.order}:{answer_index}:{answer[:20]}"
                    if title_text:
                        query = pick(TABLE_WITH_HEADER, key).format(
                            header=trim(title_text, 50), label=trim(label)
                        )
                    else:
                        query = pick(TABLE_NO_HEADER, key).format(label=trim(label))
                    if answer.casefold() in query.casefold() or query.casefold() in seen_queries:
                        continue
                    quote = squash(row)
                    if not 20 <= len(quote) <= 1000 or (quote, answer) in seen:
                        continue

                    twins = sum(1 for other in shapes if other == shape) - 1
                    family = "table_row"
                    why = "row inside one table chunk"
                    if previous:
                        family = "table_header_split"
                        why = (
                            f"header lives in chunk {header_chunk}, the row in chunk {chunk.order}"
                        )
                    elif twins >= 5:
                        family = "numeric_twin"
                        why = f"row among {twins + 1} rows of the same numeric shape"
                    if per_family[family] >= per_doc:
                        continue

                    per_family[family] += 1
                    seen.add((quote, answer))
                    seen_queries.add(query.casefold())
                    found.append(
                        {
                            "doc": doc,
                            "page": chunk.page_from + 1,
                            "quote": quote,
                            "answer": answer,
                            "label": label,
                            "caption": caption[:120],
                            "query": query,
                            "type": "table"
                            if title_text or caption
                            else ("numeric" if NUMBER.search(answer) else "fact"),
                            "kind": family,
                            "why": why,
                        }
                    )
                    break
    return found


def harvest_refusals(
    doc_texts: dict[str, str], candidates: list[dict[str, Any]], limit: int = 100
) -> list[dict[str, Any]]:
    """Near misses: the label is in the document, the column the question asks for is not.

    The corpus proves the negative (the column phrase is absent from the whole document, not
    just from the table), so a row cannot be rejected later for being answerable after all.
    """
    found: list[dict[str, Any]] = []
    seen_labels: set[str] = set()
    seen_queries: set[str] = set()
    per_doc: collections.Counter[str] = collections.Counter()
    for candidate in candidates:
        label = squash(candidate.get("label", ""))
        doc = candidate["doc"]
        if len(label) < 12 or label.casefold() in seen_labels:
            continue
        if per_doc[doc] >= 3:
            continue
        text = doc_texts.get(doc, "")
        if label.casefold() not in text:
            continue
        for column in REFUSAL_COLUMNS:
            if column.casefold() in text:
                continue
            caption = candidate.get("caption", "")
            if caption:
                query = (
                    f"Что указано в графе «{column}» для «{trim(label)}» "
                    f"в таблице «{trim(caption, 80)}»?"
                )
            else:
                query = f"Что указано в графе «{column}» для «{trim(label)}»?"
            key = query.casefold()
            if key in seen_queries:
                continue
            seen_queries.add(key)
            seen_labels.add(label.casefold())
            per_doc[doc] += 1
            found.append(
                {
                    "doc": doc,
                    "page": candidate.get("page", 1),
                    "query": query,
                    "must_refuse": True,
                    "type": "refusal",
                    "kind": "near_miss",
                    "why": f"«{label}» is in the document; column {column!r} is not",
                }
            )
            break
        if len(found) >= limit:
            break
    return found


async def build(args: argparse.Namespace) -> list[dict[str, Any]]:
    corpus = Path(args.corpus).expanduser()
    documents, broken = read_corpus(corpus)
    registry = build_registry(smoke=True)
    spec = load_spec_with_overrides(args.spec, tokenizer=str(Path(args.tokenizer).expanduser()))
    pipeline = await Pipeline.build(spec, registry)
    try:
        ingested, chunks = await ingest_corpus(pipeline, load_corpus(corpus))
    finally:
        await pipeline.aclose()

    by_document: dict[str, list[Any]] = collections.defaultdict(list)
    for chunk in chunks:
        by_document[str(chunk.document_id)].append(chunk)
    for group in by_document.values():
        group.sort(key=lambda chunk: chunk.order)

    source_of = {str(document.id): Path(document.source).stem for document in ingested}
    page_counts = {str(document.id): len(document.pages) for document in ingested}
    doc_texts = {
        Path(document.source).stem: squash(
            " ".join(block.text for page in document.pages for block in page.blocks)
        ).casefold()
        for document in documents
    }

    table_candidates: list[dict[str, Any]] = []
    for document_id, group in by_document.items():
        doc = source_of.get(document_id)
        if doc is None:
            continue
        title = doc_title(group)
        page_count = page_counts.get(document_id, 0)
        table_candidates.extend(harvest_tables(group, doc, title, page_count))
    found = harvest_refusals(doc_texts, table_candidates, limit=args.refusals)
    found.extend(table_candidates)

    for row in found:
        row.setdefault("must_refuse", False)
        if not row.get("must_refuse"):
            row.setdefault("reference_answer", row.get("answer", ""))
        row.setdefault("type", "fact")
    print(f"documents {len(documents)} (parser refusals {broken}), chunks {len(chunks)}")
    print(
        "harvested",
        len(found),
        "by family:",
        dict(collections.Counter(row["kind"] for row in found)),
    )
    return found


def write(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print("wrote", len(rows), "->", path)


def read(path: str) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def command_harvest(args: argparse.Namespace) -> int:
    rows = anyio.run(build, args)
    write(Path(args.out), rows)
    return 0


def command_check(args: argparse.Namespace) -> int:
    corpus = Corpus(Path(args.corpus).expanduser())
    rows = [row for path in args.rows for row in read(path)]
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        candidate = dict(row)
        candidate.setdefault("id", f"tmp-{row['kind']}-{index:04d}")
        if not candidate.get("must_refuse"):
            candidate.setdefault(
                "evidence",
                [
                    {
                        "document_id": candidate["doc"],
                        "page": candidate["page"],
                        "quote": candidate["quote"],
                    }
                ],
            )
        problems = check_row(candidate, corpus)
        if problems and candidate.get("evidence"):
            # The chunk's own page field is a span, not an anchor: a chunk that starts on page
            # 4 and ends on page 9 carries rows from all six. The corpus knows the truth, so
            # take the page from it instead of rejecting a good quote for a bad page number.
            page_problems = [item for item in problems if item.startswith("quote found on page")]
            if page_problems and len(page_problems) == len(problems):
                found = re.findall(r"page \[(\d+(?:, \d+)*)\]", problems[0])
                if found and "," not in found[0]:
                    candidate["evidence"][0]["page"] = int(found[0])
                    candidate["page"] = int(found[0])
                    problems = check_row(candidate, corpus)
        if problems:
            rejected.append({**candidate, "problems": problems})
        else:
            accepted.append(candidate)
    print(f"accepted {len(accepted)}, rejected {len(rejected)}")
    for row in rejected[:10]:
        print("  reject", row["id"], row["problems"])
    write(Path(args.out), accepted)
    # `golden_rank.py` loads the rows through the evaluator's schema, which forbids the
    # harvest metadata (`kind`, `why`, `label`). Keep the two files apart: the full rows go
    # to `select`, the schema-only copy goes to the ranker.
    rank_rows = []
    for row in accepted:
        record = {
            "id": row["id"],
            "query": row["query"],
            "type": row["type"],
            "must_refuse": bool(row.get("must_refuse")),
        }
        if not record["must_refuse"]:
            record["reference_answer"] = row["reference_answer"]
            record["evidence"] = row["evidence"]
        rank_rows.append(record)
    write(Path(args.rank_out), rank_rows)
    if args.rejected:
        write(Path(args.rejected), rejected)
    return 0


FAMILY_ORDER = (
    "table_header_split",
    "table_deep",
    "numeric_twin",
    "table_cross_page",
    "table_row",
    "list_deep",
    "short_merge",
    "sentence_start",
    "drafted",
    "near_miss",
    "refusal_draft",
)


def priority(row: dict[str, Any]) -> int:
    try:
        return FAMILY_ORDER.index(row.get("kind", "drafted"))
    except ValueError:
        return len(FAMILY_ORDER)


def command_select(args: argparse.Namespace) -> int:
    """Quotas, one row per gold chunk, page-disjoint splits, ids and the sidecar.

    Three rules decide what survives, and none of them looks at a score:

    * one row per gold chunk - two questions about one chunk are one observation, and a
      bootstrap over them would report a confidence it has not earned;
    * a quote may resolve into at most four chunks, as in v1;
    * the hard half is capped by family so that one geodesy table cannot become the set.
    """
    rows = read(args.rows)
    payload = json.loads(Path(args.ranks).read_text(encoding="utf-8"))
    ranks = {row["id"]: row for row in payload["rows"]}
    answerable = [row for row in rows if not row.get("must_refuse")]
    refusals = [row for row in rows if row.get("must_refuse")]

    used: set[str] = set()
    kept_answerable: list[dict[str, Any]] = []
    dropped_by_chunk = 0
    for row in sorted(answerable, key=lambda item: priority(item)):
        rank = ranks.get(row["id"], {})
        gold = tuple(rank.get("gold_chunks") or ())
        if not gold:
            continue
        if len(gold) > args.max_gold:
            continue
        if set(gold) & used:
            dropped_by_chunk += 1
            continue
        used.update(gold)
        kept_answerable.append({**row, "rank": rank, "gold_chunks": list(gold)})

    hard = [row for row in kept_answerable if row["rank"].get("hard")]
    easy = [row for row in kept_answerable if not row["rank"].get("hard")]

    def balanced(pool: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
        """Round-robin over families: a slice where one table is half the rows is not a slice."""
        buckets: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for row in pool:
            buckets[row.get("kind", "drafted")].append(row)
        order = sorted(buckets, key=lambda key: (-len(buckets[key]), key))
        picked: list[dict[str, Any]] = []
        while len(picked) < limit and any(buckets[key] for key in order):
            for key in order:
                if buckets[key] and len(picked) < limit:
                    picked.append(buckets[key].pop(0))
        return picked

    chosen = balanced(hard, args.hard) + balanced(easy, args.easy)
    kept_refusals = balanced(refusals, args.refusals)

    # Page-disjoint splits: a page belongs to one side only, so heldout is not scored
    # against a neighbour the dev side already tuned on.
    heldout_target = int(len(chosen) * args.heldout_share) + 1
    pages: dict[str, str] = {}
    heldout_rows: list[dict[str, Any]] = []
    dev_rows: list[dict[str, Any]] = []
    for row in sorted(chosen, key=lambda item: (item["doc"], item.get("page", 0))):
        key = f"{row['doc']}:{row.get('page', 0)}"
        side = pages.get(key)
        if side is None:
            side = "heldout" if len(heldout_rows) < heldout_target else "dev"
            pages[key] = side
        (heldout_rows if side == "heldout" else dev_rows).append(row)
    for row in kept_refusals:
        key = f"{row['doc']}:{row.get('page', 0)}"
        side = pages.get(key, "dev" if len(dev_rows) > len(heldout_rows) else "heldout")
        pages[key] = side
        row["split"] = side
    for row in dev_rows:
        row["split"] = "dev"
    for row in heldout_rows:
        row["split"] = "heldout"

    final = sorted(
        dev_rows + heldout_rows + kept_refusals,
        key=lambda item: (item["split"], item["doc"], item.get("page", 0)),
    )
    labels: dict[str, Any] = {}
    out_rows: list[dict[str, Any]] = []
    for number, row in enumerate(final, start=1):
        identifier = f"rv2-{number:03d}"
        record = {
            "id": identifier,
            "query": row["query"],
            "type": row["type"],
            "must_refuse": bool(row.get("must_refuse")),
        }
        if not record["must_refuse"]:
            record["reference_answer"] = row["reference_answer"]
            record["evidence"] = [
                {"document_id": item["document_id"], "page": item["page"], "quote": item["quote"]}
                for item in row["evidence"]
            ]
        record["split"] = row["split"]
        out_rows.append(record)
        labels[identifier] = {
            "kind": row.get("kind", "drafted"),
            "type": row["type"],
            "split": row["split"],
            "hard": bool(row.get("rank", {}).get("hard")),
            "dense_rank": row.get("rank", {}).get("dense_rank"),
            "lexical_rank": row.get("rank", {}).get("lexical_rank"),
            "quotes": len(record.get("evidence", ())),
            "documents": sorted({item["document_id"] for item in record.get("evidence", ())}),
            "gold_chunks": row.get("gold_chunks", []),
            "why": row.get("why", ""),
        }

    write(Path(args.out), out_rows)
    Path(args.labels).write_text(
        json.dumps(labels, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    answerable_final = [row for row in out_rows if not row["must_refuse"]]
    hard_final = [row for row in labels.values() if row["hard"]]
    print(
        json.dumps(
            {
                "rows": len(out_rows),
                "answerable": len(answerable_final),
                "refusals": len(out_rows) - len(answerable_final),
                "hard": len(hard_final),
                "hard_share": round(len(hard_final) / max(1, len(answerable_final)), 3),
                "dropped_same_chunk": dropped_by_chunk,
                "dropped_no_gold": len(answerable) - len(kept_answerable) - dropped_by_chunk,
                "split": dict(collections.Counter(row["split"] for row in out_rows)),
                "kinds": dict(collections.Counter(row["kind"] for row in labels.values())),
                "types": dict(collections.Counter(row["type"] for row in out_rows)),
                "labels": args.labels,
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    return 0


async def verify_final(args: argparse.Namespace) -> int:
    """Read the finished file the way the evaluator will: resolve quotes, count gold."""
    corpus = Path(args.corpus).expanduser()
    registry = build_registry(smoke=True)
    spec = load_spec_with_overrides(args.spec, tokenizer=str(Path(args.tokenizer).expanduser()))
    pipeline = await Pipeline.build(spec, registry)
    try:
        documents, chunks = await ingest_corpus(pipeline, load_corpus(corpus))
        dataset = load_dataset(Path(args.dataset))
        resolved = resolve_evidence(dataset, chunks, documents)
    finally:
        await pipeline.aclose()

    labels = json.loads(Path(args.labels).read_text(encoding="utf-8")) if args.labels else {}
    problems: list[str] = []
    pages: dict[str, set[str]] = {"dev": set(), "heldout": set()}
    golds: list[int] = []
    documents_seen: set[str] = set()
    for question in resolved.questions:
        label = labels.get(question.id, {})
        side = label.get("split", "dev")
        gold = tuple(question.relevant_chunk_ids)
        if question.must_refuse:
            if gold:
                problems.append(f"{question.id}: refusal carries gold chunks")
            continue
        if not gold:
            problems.append(f"{question.id}: quote resolves into no chunk")
            continue
        golds.append(len(gold))
        if len(gold) > args.max_gold:
            problems.append(f"{question.id}: quote resolves into {len(gold)} chunks")
        for item in question.evidence:
            documents_seen.add(item.document_id)
            pages[side].add(f"{item.document_id}:{item.page}")
    overlap = pages["dev"] & pages["heldout"]
    if overlap:
        problems.append(f"dev/heldout share {len(overlap)} pages")
    print(
        json.dumps(
            {
                "rows": len(dataset.questions),
                "answerable": sum(1 for q in dataset.questions if not q.must_refuse),
                "gold_chunks_total": sum(golds),
                "median_gold_per_question": sorted(golds)[len(golds) // 2] if golds else 0,
                "documents_labelled": len(documents_seen),
                "documents_in_corpus": len(documents),
                "pages_dev": len(pages["dev"]),
                "pages_heldout": len(pages["heldout"]),
                "page_overlap": len(overlap),
                "problems": problems[:20],
                "problem_count": len(problems),
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    return 1 if problems else 0


def command_packet(args: argparse.Namespace) -> int:
    """Print the blocks of one page (or write one file per page) for the drafting agents."""
    documents, _ = read_corpus(Path(args.corpus).expanduser())
    out = Path(args.out).expanduser() if args.out else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    written = 0
    for document in documents:
        stem = Path(document.source).stem
        if args.doc and args.doc not in stem:
            continue
        pages = list(document.pages)
        if args.per_doc:
            # The best pages, not the first ones: drafting wants pages that carry prose and
            # tables, and a set where every question comes from a cover page is a set of
            # questions about cover pages.
            def weight(item: Any) -> int:
                return sum(
                    len(block.text)
                    for block in item.blocks
                    if block.type in {"text", "caption", "table", "list", "title"}
                )

            pages = sorted(pages, key=weight, reverse=True)[: args.per_doc]
            pages.sort(key=lambda item: item.index)
        for page in pages:
            number = page.index + 1
            if args.page and number != args.page:
                continue
            lines = [f"# {stem} page {number}", ""]
            for block in page.blocks:
                if not block.text.strip():
                    continue
                lines.append(f"[{block.type}] {block.text}")
            body = "\n".join(lines)
            if out:
                (out / f"{stem}__p{number:03d}.txt").write_text(body, encoding="utf-8")
                written += 1
            else:
                print(body)
    if out:
        print("wrote", written, "packets ->", out)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    harvest = sub.add_parser("harvest", help="structural candidates from the corpus")
    harvest.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    harvest.add_argument("--tokenizer", default=str(DEFAULT_TOKENIZER))
    harvest.add_argument("--spec", default=str(DEFAULT_SPEC))
    harvest.add_argument("--refusals", type=int, default=40)
    harvest.add_argument("--out", default="/tmp/retrieval-v2/candidates.jsonl")
    harvest.set_defaults(func=command_harvest)

    check = sub.add_parser("check", help="validate rows against the corpus")
    check.add_argument("--rows", nargs="+", required=True)
    check.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    check.add_argument("--out", default="/tmp/retrieval-v2/accepted.jsonl")
    check.add_argument("--rank-out", default="/tmp/retrieval-v2/accepted.rank.jsonl")
    check.add_argument("--rejected", default="/tmp/retrieval-v2/rejected.jsonl")
    check.set_defaults(func=command_check)

    packet = sub.add_parser("packet", help="dump page blocks for the drafting agents")
    packet.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    packet.add_argument("--doc", default="", help="substring of the document stem")
    packet.add_argument("--page", type=int, default=0)
    packet.add_argument("--out", default="", help="directory: one file per page instead of stdout")
    packet.add_argument(
        "--per-doc", type=int, default=0, help="only the N richest pages per document"
    )
    packet.set_defaults(func=command_packet)

    select = sub.add_parser("select", help="quotas, splits, ids (after golden_rank.py)")
    select.add_argument("--rows", required=True)
    select.add_argument("--ranks", required=True)
    select.add_argument("--out", default="data/golden/distill-full100-v2.jsonl")
    select.add_argument("--labels", default="data/golden/distill-full100-v2.labels.json")
    select.add_argument("--hard", type=int, default=120, help="cap on rows outside dense top-40")
    select.add_argument("--easy", type=int, default=130, help="cap on rows inside dense top-40")
    select.add_argument("--refusals", type=int, default=100)
    select.add_argument("--max-gold", type=int, default=4)
    select.add_argument("--heldout-share", type=float, default=0.35)
    select.set_defaults(func=command_select)

    verify = sub.add_parser("verify", help="resolve the finished file against the corpus")
    verify.add_argument("--dataset", default="data/golden/distill-full100-v2.jsonl")
    verify.add_argument("--labels", default="data/golden/distill-full100-v2.labels.json")
    verify.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    verify.add_argument("--tokenizer", default=str(DEFAULT_TOKENIZER))
    verify.add_argument("--spec", default=str(DEFAULT_SPEC))
    verify.add_argument("--max-gold", type=int, default=4)
    verify.set_defaults(func=lambda args: anyio.run(verify_final, args))

    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
