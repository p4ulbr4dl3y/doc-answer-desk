"""Validate drafted golden-set rows against the corpus.

A draft is accepted only if the machine can prove that its quote exists verbatim in one
block of the stated page, that the answer is a substring of the quote, and that neither the
question nor the quote repeats another row. Everything else is reported with a reason: a
near-miss is usually a broken quote, not a worthless question.

Usage:
    uv run python labs/golden_check.py \
        --parts '/tmp/opencode/golden-v1/parts/part-*.jsonl' \
        --v0 data/golden/distill-subset30-v0.jsonl \
        --accepted /tmp/opencode/golden-v1/accepted.jsonl \
        --report /tmp/opencode/golden-v1/report.json
"""

from __future__ import annotations

import argparse
import glob
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from corpus_io import read_corpus

ALLOWED = frozenset({"text", "title", "list", "caption", "footnote", "table", "other"})
TYPES = frozenset({"fact", "numeric", "table", "multi_hop", "short", "refusal"})
MIN_QUOTE = 20
MAX_QUOTE = 1000
SPACE = re.compile(r"\s+")


def squash(text: str) -> str:
    return SPACE.sub(" ", text).strip()


def norm_query(text: str) -> str:
    return squash(text).lower()


class Corpus:
    def __init__(self, root: Path) -> None:
        documents, broken = read_corpus(root)
        self.broken = broken
        self.by_doc: dict[str, dict[int, list[tuple[str, str]]]] = {}
        for document in documents:
            stem = Path(document.source).stem
            pages: dict[int, list[tuple[str, str]]] = {}
            for page in document.pages:
                blocks = [
                    (block.type, squash(block.text))
                    for block in page.blocks
                    if block.type in ALLOWED and squash(block.text)
                ]
                pages[page.index + 1] = blocks
            self.by_doc[stem] = pages

    def find(self, doc: str, page: int | None, quote: str) -> list[int]:
        """Pages where the quote is a substring of one block of `doc`."""
        found = []
        for number, blocks in self.by_doc.get(doc, {}).items():
            if any(quote in text for _, text in blocks):
                found.append(number)
        return found


def check_row(row: dict[str, Any], corpus: Corpus) -> list[str]:
    problems: list[str] = []
    missing = [key for key in ("id", "query", "type", "must_refuse") if key not in row]
    if missing:
        return [f"missing fields {missing}"]
    if row["type"] not in TYPES:
        problems.append(f"unknown type {row['type']!r}")
    if not str(row["query"]).strip():
        problems.append("empty query")
    if row["type"] == "refusal":
        if not row.get("must_refuse"):
            problems.append("refusal row without must_refuse")
        if row.get("evidence") or row.get("reference_answer"):
            problems.append("refusal row carries evidence or answer")
        return problems
    if row.get("must_refuse"):
        problems.append("answerable row marked must_refuse")
    evidence = row.get("evidence") or []
    if not evidence:
        problems.append("no evidence")
    if row["type"] == "multi_hop" and len(evidence) < 2:
        problems.append("multi_hop with fewer than two quotes")
    if row["type"] == "short" and len(norm_query(str(row["query"])).split()) > 5:
        # `short` is the keyword-query regime of v0 (2-5 words), not "a question with a short
        # answer". A long question labelled short would be scored as a keyword query it is not.
        problems.append("short query longer than 5 words")
    answer = row.get("reference_answer")
    if not answer or not str(answer).strip():
        problems.append("empty reference_answer")
    elif norm_query(str(answer)) in norm_query(str(row["query"])):
        # A question that already states its answer measures nothing: the retriever can match
        # the query to the quote without the answer's span being needed.
        problems.append("answer appears in the query")
    quotes = []
    for item in evidence:
        doc = str(item.get("document_id", ""))
        quote = squash(str(item.get("quote", "")))
        page = item.get("page")
        if not doc or not quote:
            problems.append("evidence without document_id or quote")
            continue
        if "\n" in str(item.get("quote", "")):
            problems.append("quote contains a newline")
        if len(quote) < MIN_QUOTE:
            problems.append(f"quote shorter than {MIN_QUOTE} chars")
        if len(quote) > MAX_QUOTE:
            problems.append(f"quote longer than {MAX_QUOTE} chars")
        if doc not in corpus.by_doc:
            problems.append(f"unknown document {doc!r}")
            continue
        pages = corpus.find(doc, page, quote)
        if not pages:
            problems.append(f"quote not found in {doc!r} page {page}")
        elif page is not None and int(page) not in pages:
            problems.append(f"quote found on page {pages}, not {page}")
        quotes.append(quote)
    if answer and quotes and not any(squash(str(answer)) in quote for quote in quotes):
        problems.append("answer is not a substring of any quote")
    return problems


def overlap_words(query: str, quotes: list[str], size: int = 8) -> bool:
    """True when the question copies a long run of the quote: the task becomes substring search."""
    words = norm_query(query).split()
    if len(words) < size:
        return False
    wanted = {tuple(words[start : start + size]) for start in range(len(words) - size + 1)}
    for quote in quotes:
        quote_words = norm_query(quote).split()
        for start in range(len(quote_words) - size + 1):
            if tuple(quote_words[start : start + size]) in wanted:
                return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--parts", default="/tmp/opencode/golden-v1/parts/part-*.jsonl")
    parser.add_argument("--corpus", default=str(Path.home() / "work/corpus/distill-ocr/subset30"))
    parser.add_argument("--v0", default="data/golden/distill-subset30-v0.jsonl")
    parser.add_argument("--accepted", default="/tmp/opencode/golden-v1/accepted.jsonl")
    parser.add_argument("--report", default="/tmp/opencode/golden-v1/report.json")
    args = parser.parse_args()

    corpus = Corpus(Path(args.corpus))
    paths = sorted(glob.glob(args.parts))
    if not paths:
        raise SystemExit(f"no parts matched {args.parts}")

    v0_queries = set()
    v0_quotes: list[str] = []
    if Path(args.v0).exists():
        for line in Path(args.v0).read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                v0_queries.add(norm_query(row["query"]))
                v0_quotes.extend(squash(item["quote"]) for item in row.get("evidence") or [])

    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_queries: dict[str, str] = {}
    seen_quotes: dict[str, str] = {}

    for path in paths:
        for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                rejected.append({"file": path, "line": number, "problems": [f"bad JSON: {exc}"]})
                continue
            problems = check_row(row, corpus)
            query = norm_query(str(row.get("query", "")))
            if row.get("id") in seen_ids:
                problems.append("duplicate id")
            if query in seen_queries:
                problems.append(f"duplicate query of {seen_queries[query]}")
            if query in v0_queries:
                problems.append("query repeats v0")
            for item in row.get("evidence") or []:
                quote = squash(str(item.get("quote", "")))
                if quote in seen_quotes:
                    problems.append(f"duplicate quote of {seen_quotes[quote]}")
                elif any(quote in old or old in quote for old in v0_quotes):
                    problems.append("quote repeats v0")
            if (
                not problems
                and (row.get("evidence") or [])
                and overlap_words(
                    str(row["query"]), [squash(str(item["quote"])) for item in row["evidence"]]
                )
            ):
                problems.append("query copies a long run of the quote")
            if problems:
                rejected.append({"file": Path(path).name, "line": number, "id": row.get("id")})
                rejected[-1]["problems"] = problems
                continue
            accepted.append(row)
            seen_ids.add(str(row["id"]))
            seen_queries[query] = str(row["id"])
            for item in row.get("evidence") or []:
                seen_quotes[squash(str(item["quote"]))] = str(row["id"])

    Path(args.accepted).parent.mkdir(parents=True, exist_ok=True)
    Path(args.accepted).write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in accepted) + "\n", encoding="utf-8"
    )

    types = Counter(row["type"] for row in accepted)
    quotes = Counter(len(row.get("evidence") or []) for row in accepted)
    report = {
        "parts": [Path(path).name for path in paths],
        "documents": len(corpus.by_doc),
        "refused_pages": corpus.broken,
        "accepted": len(accepted),
        "rejected": len(rejected),
        "types": dict(sorted(types.items())),
        "evidence_per_row": dict(sorted(quotes.items())),
        "documents_covered": len(
            {item["document_id"] for row in accepted for item in row.get("evidence") or []}
        ),
        "rejects": rejected,
    }
    Path(args.report).write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )

    print(f"accepted {len(accepted)}, rejected {len(rejected)}")
    print(f"types {dict(sorted(types.items()))}")
    print(f"evidence per row {dict(sorted(quotes.items()))}")
    print(f"documents covered {report['documents_covered']} of {len(corpus.by_doc)}")
    reasons = Counter(
        problem.split(" of ")[0].split(" in ")[0] for row in rejected for problem in row["problems"]
    )
    for reason, count in reasons.most_common(12):
        print(f"  {count:4}  {reason}")
    print(f"written: {args.accepted}")
    print(f"written: {args.report}")
    return 0 if accepted else 1


if __name__ == "__main__":
    raise SystemExit(main())
