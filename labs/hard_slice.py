"""Build the hard-v2 slice: questions whose gold chunk is hard for dense retrieval.

The v1 set was drafted from "target blocks spread over pages", and it came out easy: 7 of
200 answerable rows (3.5%) had their gold outside the dense top-40. The DoD asked for 25%.
The lesson was not to draft more questions - it was to pick *structurally* hard places:
tables that the layout chunker splits into many chunks, where every row looks the same to a
dense encoder and only the row key tells them apart.

This script builds the slice from four structural sources and two rules:

    table_row     a funding cell deep inside a 7-chunk plan table
    prof_standard a profession -> order number inside a 20-chunk list
    area_count    a count cell in a 29-row summary table
    coordinate    a coordinate row in a 40-chunk geodesy document
    near_miss     a refusal: the topic is in the corpus, the exact fact is not

Every quote is taken from the parsed block, never retyped, so it is verbatim by
construction. Each candidate is then resolved through the real layout chunker (with the
production tokenizer) and only one question per gold chunk is kept: two questions about the
same chunk are one observation, not two, and a bootstrap over them would be a lie.

    uv run python labs/hard_slice.py            # writes data/golden/distill-subset30-hard-v2.jsonl
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import anyio
from ocrrag_core import ConfigError, Pipeline
from ocrrag_eval import build_registry, ingest_corpus, load_corpus, resolve_evidence
from ocrrag_eval.dataset import Dataset, Evidence, Question
from ocrrag_eval.runner import load_spec_with_overrides

sys.path.insert(0, str(Path(__file__).parent))
from corpus_io import read_corpus

SPACE = re.compile(r"\s+")
TAG = re.compile(r"<[^>]+>")
CELL = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S)
ROW = re.compile(r"<tr>(.*?)</tr>", re.S)
MONEY = re.compile(r"^\d[\d\s]*(?:[.,]\d+)?$")
COORD = re.compile(r"^\d+\.\d+$")
SECTION = re.compile(r"№\s*(\d+/\d{4})")

DEFAULT_CORPUS = Path.home() / "work/corpus/distill-ocr/subset30"
DEFAULT_TOKENIZER = Path.home() / "models/gguf/tokenizer-giga.json"
DEFAULT_OUT = Path("data/golden/distill-subset30-hard-v2.jsonl")
DEFAULT_LABELS = Path("data/golden/distill-subset30-hard-v2.labels.json")
DEFAULT_SPEC = Path("configs/experiments/smoke-replay.yaml")
DEFAULT_EXCLUDE = Path("data/golden/distill-subset30-v1.jsonl")


def squash(text: str) -> str:
    return SPACE.sub(" ", text).strip()


def cells(row: str) -> list[str]:
    return [squash(html.unescape(TAG.sub(" ", cell))) for cell in CELL.findall(row)]


def is_money(text: str) -> bool:
    if not MONEY.match(text) or sum(char.isdigit() for char in text) < 4:
        return False
    return float(text.replace(" ", "").replace(",", ".")) != 0


def rows_of(block_text: str) -> list[str]:
    return [squash(row) for row in ROW.findall(block_text)]


def _doc(documents: dict[str, Any], stem: str) -> Any:
    if stem not in documents:
        raise SystemExit(f"document {stem!r} is not in the corpus")
    return documents[stem]


def infplan(documents: dict[str, Any]) -> list[dict[str, Any]]:
    """Funding cells in the 2017-2019 FNS informatisation plan: 7 chunks, ~30 rows."""
    document = _doc(documents, "finance__data-nalog-ru__infplan17_1819-d04ed63a")
    found: list[dict[str, Any]] = []
    for page in document.pages:
        for block in page.blocks:
            if block.type != "table":
                continue
            for row in rows_of(block.text):
                values = cells(row)
                names = [c for c in values if re.search(r"[А-Яа-яЁё]", c) and len(c) >= 10]
                if not names:
                    continue
                name = max(names, key=len)
                if "ИТОГО" in name or "ВСЕГО" in name:
                    continue
                tail = values[values.index(name) + 1 :]
                money = [c for c in tail if is_money(c)]
                if not money:
                    continue
                found.append(
                    {
                        "doc": Path(document.source).stem,
                        "page": page.index + 1,
                        "quote": row,
                        "query": (
                            "Какое финансирование в очередном финансовом году "
                            f"предусмотрено на {name}?"
                        ),
                        "answer": money[0],
                        "type": "table",
                        "kind": "table_row",
                        "why": "funding cell in a plan table split across chunks",
                    }
                )
    return found


def prof_standard(documents: dict[str, Any]) -> list[dict[str, Any]]:
    """Profession -> order number in the 2021 professional-standards review (20 chunks)."""
    document = _doc(documents, "hr__vcot-info__623ae38512cce555241164-43b9043d")
    found: list[dict[str, Any]] = []
    for page in document.pages:
        for block in page.blocks:
            if block.type != "table":
                continue
            for row in rows_of(block.text):
                values = cells(row)
                order = re.search(r"№\s*_?(\d+)н", " | ".join(values))
                if not order:
                    continue
                names = [
                    c
                    for c in values
                    if re.search(r"[А-Яа-яЁё]", c)
                    and 3 < len(c) < 140
                    and "утв." not in c
                    and not c.startswith("№")
                ]
                if not names:
                    continue
                name = max(names, key=len)
                found.append(
                    {
                        "doc": Path(document.source).stem,
                        "page": page.index + 1,
                        "quote": row,
                        "query": (
                            "Каким приказом Минтруда России утверждён "
                            f"профессиональный стандарт «{name}»?"
                        ),
                        "answer": f"{order.group(1)}н",
                        "type": "fact",
                        "kind": "prof_standard",
                        "why": "profession row in a long standards list",
                    }
                )
    return found


def area_count(documents: dict[str, Any]) -> list[dict[str, Any]]:
    """Count per professional area in the 29-row summary table (one chunk)."""
    document = _doc(documents, "hr__vcot-info__623ae38512cce555241164-43b9043d")
    found: list[dict[str, Any]] = []
    for page in document.pages:
        for block in page.blocks:
            if block.type != "table" or "Количество профессиональных стандартов" not in block.text:
                continue
            for row in rows_of(block.text):
                values = cells(row)
                if len(values) != 2 or not values[1].strip().isdigit():
                    continue
                found.append(
                    {
                        "doc": Path(document.source).stem,
                        "page": page.index + 1,
                        "quote": row,
                        "query": (
                            "Сколько профессиональных стандартов утверждено "
                            f"в области «{values[0]}»?"
                        ),
                        "answer": values[1],
                        "type": "numeric",
                        "kind": "area_count",
                        "why": "count cell among 29 similar rows",
                    }
                )
    return found


def coordinate(documents: dict[str, Any]) -> list[dict[str, Any]]:
    """Longitude of a point in the geodesy appendix (40 chunks, identical headers)."""
    document = _doc(documents, "ecology__mnr-gov-ru__12-20-a7c5f6a2")
    found: list[dict[str, Any]] = []
    for page in document.pages:
        section = None
        for block in page.blocks:
            if block.type != "table":
                match = SECTION.search(block.text)
                section = match.group(1) if match else section
        if section is None:
            continue
        tables = [
            block
            for block in page.blocks
            if block.type == "table" and "Координата начальной точки" in block.text
        ]
        if len(tables) != 1:
            continue
        for row in rows_of(tables[0].text):
            values = cells(row)
            if len(values) < 6 or not values[0].isdigit():
                continue
            if not COORD.match(values[4]) or not COORD.match(values[5]):
                continue
            found.append(
                {
                    "doc": Path(document.source).stem,
                    "page": page.index + 1,
                    "quote": row,
                    "query": (
                        f"Какая долгота начальной точки {values[0]} в привязке "
                        f"участка лесовосстановления № {section}?"
                    ),
                    "answer": values[4],
                    "type": "numeric",
                    "kind": "coordinate",
                    "why": "coordinate row in a 20-row geodesy table",
                }
            )
    return found


def rosstat(documents: dict[str, Any]) -> list[dict[str, Any]]:
    """Score cells in the 2019 financial-management form (2 chunks)."""
    document = _doc(documents, "finance__rosstat-gov-ru__sved-1-70408cbc")
    found: list[dict[str, Any]] = []
    for page in document.pages:
        for block in page.blocks:
            if block.type != "table":
                continue
            for row in rows_of(block.text):
                values = cells(row)
                if len(values) < 3 or not values[0].strip().isdigit():
                    continue
                name = values[1]
                if not re.search(r"[А-Яа-яЁё]", name) or len(name) < 30:
                    continue
                if not re.match(r"^\d+[.,]\d+$", values[2]):
                    continue
                found.append(
                    {
                        "doc": Path(document.source).stem,
                        "page": page.index + 1,
                        "quote": row,
                        "query": f"Какое значение показателя «{name}» указано в графе «Оценка»?",
                        "answer": values[2],
                        "type": "numeric",
                        "kind": "score",
                        "why": "score cell in a form table",
                    }
                )
    return found


# Near-miss refusals: the entity is in the document, the asked parameter is not. `entity`
# must occur in the document text, `absent` must not - a check the script enforces, because
# a refusal whose fact is actually present is a wrong label, not a hard question.
PROCUREMENT = "procurement__www-mosvodokanal-ru__20-20-20-20-20-20-20-20-20-20-201-20-202-e5400a94"

REFUSALS: tuple[dict[str, str], ...] = (
    {
        "doc": PROCUREMENT,
        "query": (
            "Сколько работников Общества прошли обучение по теме "
            "«Противодействие коррупции» во втором полугодии 2026 года?"
        ),
        "entity": "обучение",
        "absent": "второго полугодия",
        "why": "the report covers the first half of 2026 only",
    },
    {
        "doc": PROCUREMENT,
        "query": (
            "Какая сумма возвращена в бюджет по результатам "
            "антикоррупционных проверок в первом полугодии 2026 года?"
        ),
        "entity": "антикоррупционн",
        "absent": "возвращ",
        "why": "the report never mentions money returned to the budget",
    },
    {
        "doc": "finance__rosstat-gov-ru__sved-1-70408cbc",
        "query": ("Какая итоговая оценка качества финансового менеджмента у Росстата за 2020 год?"),
        "entity": "итоговая оценка",
        "absent": "2020",
        "why": "the form is filled for 2019 only",
    },
    {
        "doc": "finance__rosstat-gov-ru__sved-1-70408cbc",
        "query": "Какая оценка по группе «Управление персоналом» указана в форме?",
        "entity": "итоговая оценка",
        "absent": "Управление персоналом",
        "why": "the form scores five other groups, not personnel",
    },
    {
        "doc": "finance__data-nalog-ru__infplan17_1819-d04ed63a",
        "query": "Какое финансирование предусмотрено на АИС «Маркировка» в 2027 году?",
        "entity": "Маркировка",
        "absent": "2027",
        "why": "the plan covers 2017-2019",
    },
    {
        "doc": "finance__data-nalog-ru__infplan17_1819-d04ed63a",
        "query": (
            "Какое финансирование предусмотрено на АИС «Маркировка» "
            "за счёт средств местного бюджета?"
        ),
        "entity": "Маркировка",
        "absent": "местного бюджета",
        "why": "the plan is financed from the federal budget only",
    },
    {
        "doc": "finance__data-nalog-ru__infplan17_1819-d04ed63a",
        "query": "Какое финансирование предусмотрено на систему «Электронный бюджет»?",
        "entity": "информатизации",
        "absent": "Электронный бюджет",
        "why": "the FNS plan does not list the Electronic Budget system",
    },
    {
        "doc": "hr__vcot-info__623ae38512cce555241164-43b9043d",
        "query": ("Сколько профессиональных стандартов утверждено в области «Ветеринария»?"),
        "entity": "профессиональных стандартов",
        "absent": "Ветеринария",
        "why": "the summary table lists 29 areas, veterinary medicine is not one of them",
    },
    {
        "doc": "hr__vcot-info__623ae38512cce555241164-43b9043d",
        "query": (
            "Сколько профессиональных стандартов разработано за счёт "
            "средств региональных бюджетов в 2021 году?"
        ),
        "entity": "профессиональных стандартов",
        "absent": "региональн",
        "why": "the review reports federal and initiative funding only",
    },
    {
        "doc": "ecology__mnr-gov-ru__12-20-a7c5f6a2",
        "query": ("Какая площадь участка лесовосстановления № 99/2026 указана в проекте?"),
        "entity": "участка лесовосстановления",
        "absent": "99/2026",
        "why": "the file contains sections 11/2026 and 12/2026, not 99/2026",
    },
)


def document_text(document: Any) -> str:
    return squash(" ".join(block.text for page in document.pages for block in page.blocks))


def check_refusals(documents: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for row in REFUSALS:
        document = _doc(documents, row["doc"])
        text = document_text(document).casefold()
        if row["entity"].casefold() not in text:
            raise SystemExit(f"{row['query'][:60]!r}: entity {row['entity']!r} is absent too")
        if row["absent"].casefold() in text:
            raise SystemExit(f"{row['query'][:60]!r}: {row['absent']!r} is present, not a refusal")
        found.append(
            {
                "doc": row["doc"],
                "query": row["query"],
                "must_refuse": True,
                "type": "refusal",
                "kind": "near_miss",
                "why": row["why"],
            }
        )
    return found


def _labelled_chunks(path: Path, chunks: Any, documents: Any) -> set[str]:
    """Chunk ids v1 already labels, resolved through this ingest."""
    if not path.exists():
        return set()
    questions = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if not row.get("evidence"):
            continue
        questions.append(
            Question(
                id=row["id"],
                query=row["query"],
                evidence=tuple(Evidence(**item) for item in row["evidence"]),
                reference_answer=row.get("reference_answer"),
            )
        )
    if not questions:
        return set()
    taken: set[str] = set()
    for question in questions:
        try:
            one = resolve_evidence(Dataset(name="v1", questions=(question,)), chunks, documents)
        except ConfigError:
            # v1 has rows whose quote no longer resolves against this ingest; they label
            # nothing here and must not stop the build.
            continue
        taken.update(one.questions[0].relevant_chunk_ids)
    return taken


async def resolve(
    candidates: list[dict[str, Any]],
    corpus: Path,
    tokenizer: Path,
    spec_path: Path,
    exclude: Path | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Drop quotes the chunker splits and keep one question per gold chunk."""
    registry = build_registry(smoke=True)
    spec = load_spec_with_overrides(spec_path, tokenizer=str(tokenizer))
    pipeline = await Pipeline.build(spec, registry)
    try:
        documents, chunks = await ingest_corpus(pipeline, load_corpus(corpus))
        by_id = {document.id: document for document in documents}
        taken = _labelled_chunks(exclude, chunks, documents) if exclude else set()
        resolved: list[dict[str, Any]] = []
        dropped: list[dict[str, Any]] = []
        for candidate in candidates:
            if candidate.get("must_refuse"):
                candidate["gold"] = []
                resolved.append(candidate)
                continue
            document_id = next(
                (
                    identifier
                    for identifier, document in by_id.items()
                    if Path(document.source).stem == candidate["doc"]
                ),
                None,
            )
            if document_id is None:
                dropped.append({**candidate, "reason": "document not ingested"})
                continue
            question = Question(
                id="candidate",
                query=candidate["query"],
                evidence=(
                    Evidence(
                        document_id=document_id,
                        page=candidate["page"],
                        quote=candidate["quote"],
                    ),
                ),
                reference_answer=candidate["answer"],
            )
            try:
                one = resolve_evidence(
                    Dataset(name="candidate", questions=(question,)), chunks, documents
                )
            except ConfigError as exc:
                dropped.append({**candidate, "reason": str(exc)})
                continue
            gold = one.questions[0].relevant_chunk_ids
            if not gold:
                dropped.append({**candidate, "reason": "no chunk carries the quote"})
                continue
            if len(gold) > 4:
                dropped.append({**candidate, "reason": f"quote resolves into {len(gold)} chunks"})
                continue
            if set(gold) & taken:
                dropped.append({**candidate, "reason": "chunk already labelled by the exclude set"})
                continue
            candidate["gold"] = list(gold)
            candidate["document_id"] = document_id
            resolved.append(candidate)
        return resolved, dropped
    finally:
        await pipeline.aclose()


# Caps per source. The extractors are not balanced - the geodesy file alone offers 88
# coordinate rows and the plan table 24 funding rows - and a slice where one template is
# 40% of the rows would make a question-level bootstrap look tighter than it is. The caps
# are structural (how many rows one template may contribute), not tuned to scores.
CAPS: dict[str, int] = {
    "table_row": 11,
    "prof_standard": 3,
    "area_count": 1,
    "coordinate": 8,
    "score": 2,
}


def select(
    resolved: list[dict[str, Any]],
    excluded: Sequence[str] = (),
    per_chunk: int = 1,
) -> list[dict[str, Any]]:
    """One question per gold chunk, capped per template so no single table dominates.

    `excluded` holds the quotes already labelled by v1: a row whose quote overlaps one of
    them would label a chunk the other set already covers, and the two sets are reported
    side by side as if they were independent.
    """
    seen: Counter[str] = Counter()
    used: Counter[str] = Counter()
    kept: list[dict[str, Any]] = []
    for candidate in resolved:
        if candidate.get("must_refuse"):
            kept.append(candidate)
            continue
        quote = squash(candidate["quote"])
        if any(quote in old or old in quote for old in excluded):
            continue
        kind = candidate["kind"]
        if used[kind] >= CAPS.get(kind, 0):
            continue
        chunk = candidate["gold"][0]
        if seen[chunk] >= per_chunk:
            continue
        seen[chunk] += 1
        used[kind] += 1
        kept.append(candidate)
    return kept


def write(
    rows: list[dict[str, Any]],
    out: Path,
    labels: Path,
    report: dict[str, Any],
) -> None:
    answerable = [row for row in rows if not row.get("must_refuse")]
    refusals = [row for row in rows if row.get("must_refuse")]
    payload = []
    sidecar: dict[str, Any] = {}
    for number, row in enumerate(answerable, start=1):
        identifier = f"h2-{number:03d}"
        payload.append(
            {
                "id": identifier,
                "query": row["query"],
                "type": row["type"],
                "must_refuse": False,
                "reference_answer": row["answer"],
                "evidence": [
                    {
                        "document_id": row["doc"],
                        "page": row["page"],
                        "quote": row["quote"],
                    }
                ],
            }
        )
        sidecar[identifier] = {
            "kind": row["kind"],
            "why": row["why"],
            "document": row["doc"],
            "page": row["page"],
            "gold_chunks": len(row["gold"]),
            "quote_chars": len(row["quote"]),
        }
    for number, row in enumerate(refusals, start=1):
        identifier = f"h2r-{number:03d}"
        payload.append(
            {
                "id": identifier,
                "query": row["query"],
                "type": "refusal",
                "must_refuse": True,
            }
        )
        sidecar[identifier] = {
            "kind": "near_miss",
            "why": row["why"],
            "document": row["doc"],
            "entity_in_corpus": True,
            "fact_absent": True,
        }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in payload) + "\n",
        encoding="utf-8",
    )
    labels.write_text(json.dumps(sidecar, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    report["written"] = {
        "answerable": len(answerable),
        "refusals": len(refusals),
        "rows": len(payload),
        "kinds": dict(sorted(Counter(row["kind"] for row in rows).items())),
        "documents": dict(sorted(Counter(row["doc"] for row in rows).items())),
        "gold_chunks": dict(
            sorted(
                Counter(
                    row["gold_chunks"] for row in sidecar.values() if "gold_chunks" in row
                ).items()
            )
        ),
    }
    print(json.dumps(report, ensure_ascii=False, indent=1))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--tokenizer", type=Path, default=DEFAULT_TOKENIZER)
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--labels", type=Path, default=DEFAULT_LABELS)
    parser.add_argument("--exclude", type=Path, default=DEFAULT_EXCLUDE)
    args = parser.parse_args()

    documents, _ = read_corpus(args.corpus)
    by_stem = {Path(document.source).stem: document for document in documents}
    candidates = (
        infplan(by_stem)
        + prof_standard(by_stem)
        + area_count(by_stem)
        + coordinate(by_stem)
        + rosstat(by_stem)
        + check_refusals(by_stem)
    )
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for candidate in candidates:
        key = squash(candidate["query"]).casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append(candidate)

    resolved, dropped = anyio.run(
        lambda: resolve(unique, args.corpus, args.tokenizer, args.spec, args.exclude)
    )
    selected = select(resolved)
    report = {
        "candidates": len(candidates),
        "unique_queries": len(unique),
        "resolved": len(resolved),
        "selected": len(selected),
        "dropped": [{"query": item["query"][:70], "reason": item["reason"]} for item in dropped],
    }
    write(selected, args.out, args.labels, report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
