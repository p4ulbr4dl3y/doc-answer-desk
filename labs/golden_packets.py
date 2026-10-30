"""Build drafting packets for golden-set v1: one JSON file per document.

Each packet carries the pages of one document (block id, type, text) and a list of target
blocks a drafter must use. Targets are spread over pages and block types, and blocks already
used by v0 are skipped, so v1 asks about text the old set does not.

The drafter's contract is narrow on purpose: the question must be answerable from the target
block alone, the quote must be a verbatim substring of that block, and the answer must be a
verbatim substring of the quote. Everything else is rejected by `golden_check.py`.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from corpus_io import read_corpus

ALLOWED = ("text", "title", "list", "caption", "footnote", "table", "other")
MIN_BLOCK_CHARS = 60
SPACE = re.compile(r"\s+")


def squash(text: str) -> str:
    return SPACE.sub(" ", text).strip()


def v0_quotes(path: Path) -> list[str]:
    if not path.exists():
        return []
    quotes = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        for item in json.loads(line).get("evidence") or []:
            quotes.append(squash(item["quote"]))
    return quotes


def used(block_text: str, quotes: list[str]) -> bool:
    """A block is used when it and a v0 quote overlap: the new quote would repeat it."""
    text = squash(block_text)
    return any(text in quote or quote in text for quote in quotes)


def pick_targets(blocks: list[dict], count: int) -> list[dict]:
    """Cover pages and types before depth: one target per page, then round-robin."""
    if not blocks:
        return []
    by_page: dict[int, list[dict]] = {}
    for block in blocks:
        by_page.setdefault(block["page"], []).append(block)
    pages = sorted(by_page)
    chosen: list[dict] = []
    seen_types: Counter[str] = Counter()
    for page in pages:
        room = [b for b in by_page[page] if b["type"] in ("text", "table", "list", "caption")]
        if not room:
            continue
        # Prefer a type not yet represented on this page and not overrepresented overall.
        room.sort(key=lambda b: (seen_types[b["type"]], -len(b["text"])))
        chosen.append(room[0])
        seen_types[room[0]["type"]] += 1
        if len(chosen) >= count:
            return chosen
    # Still short: second block on the pages that have one.
    for page in pages:
        for block in by_page[page]:
            if block in chosen or block["type"] not in ALLOWED:
                continue
            chosen.append(block)
            if len(chosen) >= count:
                return chosen
    return chosen


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", default=str(Path.home() / "work/corpus/distill-ocr/subset30"))
    parser.add_argument("--v0", default="data/golden/distill-subset30-v0.jsonl")
    parser.add_argument("--out", default="/tmp/opencode/golden-v1/packets")
    parser.add_argument("--per-doc", type=int, default=10, help="target blocks per document")
    args = parser.parse_args()

    documents, broken = read_corpus(Path(args.corpus))
    quotes = v0_quotes(Path(args.v0))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    index = []
    for number, document in enumerate(documents, start=1):
        pages = []
        candidates = []
        for page in document.pages:
            for position, block in enumerate(page.blocks):
                text = squash(block.text)
                if not text:
                    continue
                pages.append(
                    {
                        "page": page.index + 1,
                        "block": position,
                        "type": block.type,
                        "text": text,
                    }
                )
                if (
                    block.type in ALLOWED
                    and len(text) >= MIN_BLOCK_CHARS
                    and not used(text, quotes)
                ):
                    candidates.append(
                        {
                            "page": page.index + 1,
                            "block": position,
                            "type": block.type,
                            "text": text,
                        }
                    )
        targets = pick_targets(candidates, args.per_doc)
        packet = {
            "document_id": Path(document.source).stem,
            "pages": len(document.pages),
            "targets": targets,
            "blocks": pages,
        }
        path = out / f"doc-{number:02d}.json"
        path.write_text(json.dumps(packet, ensure_ascii=False, indent=1), encoding="utf-8")
        index.append(
            {
                "number": number,
                "document_id": packet["document_id"],
                "pages": packet["pages"],
                "targets": len(targets),
                "path": str(path),
            }
        )

    (out / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"documents {len(documents)}, refused pages {broken}, packets in {out}")
    for row in index:
        print(
            f"  {row['number']:02d} {row['document_id'][:48]:48} "
            f"pages {row['pages']:3} targets {row['targets']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
