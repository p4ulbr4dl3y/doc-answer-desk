"""Corpus audit before tuning the chunker: reading order, block collapse, token truth.

Principle: this script must hold for any document domain. So it uses no absolute
constants tuned to one corpus, no word lists and no per-category rules:

* coordinates come in the model's 0-1000 page frame, so vertical tolerance is a
  *fraction of page height* (`--y-tolerance`), not "50 units";
* a horizontal jump is detected by interval disjointness, not by a fixed column split;
* "collapse" is a corpus-relative outlier (robust median/MAD over page token totals)
  plus the only absolute limit that is not a guess: the embedder context window;
* every conclusion is reported per category, so a domain-specific artefact shows up
  as an outlier instead of silently becoming a default.

Sensitivity of the main metric to its only parameter is printed, so the numbers can be
read as a range, not as a point that happens to fit.

Usage:
    uv run python labs/corpus_audit.py \
        --corpus ~/work/corpus/distill-ocr/pages \
        --tokenizer ~/models/gguf/tokenizer-giga.json \
        --dump ~/audit.json
"""

from __future__ import annotations

import argparse
import html
import itertools
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import anyio
from ocrrag_core.types import BBox, Block, ChunkOptions, Document, Page
from ocrrag_lib_uocr_format.parser import ParsedBlock, ParseError, parse_pages
from ocrrag_plugin_chunker_layout import (
    DEFAULT_DROP_TYPES,
    LayoutChunker,
    LayoutSettings,
    reading_order,
)
from tokenizers import Tokenizer

# Coordinates are defined by the OCR model's output format, not by a document domain.
PAGE_FRAME = 1000
TAG_RE = re.compile(r"<[^>]+>")
TOLERANCES = (0.0, 0.005, 0.01, 0.02, 0.05)
# Embedder `max_seq_length` from the model card: a hard limit, not a tuned threshold.
EMBED_CONTEXT = 8192
# Robust outlier rule: median + k * MAD, with k stated instead of hidden.
MAD_K = 10.0
# A page is "one block" when a single block holds almost all of it.
DOMINANT_SHARE = 0.9


@dataclass(frozen=True, slots=True)
class PageFacts:
    """Everything the audit needs from one parsed page."""

    doc: str
    category: str
    page: int
    blocks: tuple[ParsedBlock, ...]
    order: tuple[int, ...]
    tokens: tuple[int, ...]

    @property
    def total_tokens(self) -> int:
        return sum(self.tokens)

    @property
    def max_block_tokens(self) -> int:
        return max(self.tokens, default=0)

    @property
    def dominant_share(self) -> float:
        return self.max_block_tokens / self.total_tokens if self.total_tokens else 0.0

    @property
    def ordered(self) -> tuple[ParsedBlock, ...]:
        return tuple(self.blocks[index] for index in self.order)


def _geometric(blocks: tuple[ParsedBlock, ...]) -> tuple[int, ...]:
    """Indices of the blocks in the production geometric reading order."""
    converted = [
        Block(
            id=str(position),
            type="text",
            text=block.text,
            bbox=BBox(x0=block.bbox[0], y0=block.bbox[1], x1=block.bbox[2], y1=block.bbox[3]),
        )
        for position, block in enumerate(blocks)
    ]
    return tuple(int(block.id) for block in reading_order(converted))


def _tokens(tokenizer: Tokenizer, text: str) -> int:
    text = text.strip()
    return len(tokenizer.encode(text, add_special_tokens=False).ids) if text else 0


def _disjoint(a: ParsedBlock, b: ParsedBlock) -> bool:
    """True when the two blocks share no horizontal band: a jump between columns."""
    return a.bbox[2] <= b.bbox[0] or b.bbox[2] <= a.bbox[0]


def _leftward(a: ParsedBlock, b: ParsedBlock) -> bool:
    return b.bbox[0] < a.bbox[0]


def inversions(page: PageFacts, tolerance: float, *, ordered: bool = False) -> int:
    """Times the reading order goes back up by more than `tolerance` of page height."""
    limit = tolerance * PAGE_FRAME
    source = page.ordered if ordered else page.blocks
    tops = [block.bbox[1] for block in source]
    return sum(1 for prev, nxt in itertools.pairwise(tops) if nxt < prev - limit)


def jumps(page: PageFacts, *, ordered: bool = False) -> tuple[int, int]:
    """(horizontal jumps, leftward jumps): column switches, and back-to-left ones."""
    source = page.ordered if ordered else page.blocks
    horizontal = 0
    leftward = 0
    for first, second in itertools.pairwise(source):
        if not _disjoint(first, second):
            continue
        horizontal += 1
        leftward += _leftward(first, second)
    return horizontal, leftward


def order_class(page: PageFacts, tolerance: float) -> str:
    back = inversions(page, tolerance)
    horizontal, _ = jumps(page)
    if back == 0 and horizontal <= 1:
        return "linear"
    if back == 0:
        return "column-major"
    if horizontal >= 2:
        return "interleaved"
    return "mixed"


def _read_pages(
    corpus: Path, limit: int | None, tokenizer: Tokenizer
) -> tuple[list[PageFacts], int]:
    """Parse the recorded pages with the production parser; count unreadable ones.

    A page that the parser rejects is counted, never guessed at: the audit must report
    the same failures the pipeline would hit.
    """
    pages: list[PageFacts] = []
    broken = 0
    for index, path in enumerate(sorted(corpus.glob("*.jsonl"))):
        if limit is not None and index >= limit:
            break
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                broken += 1
                continue
            try:
                parsed = parse_pages(record.get("raw", ""), first_index=record["page"] - 1)
            except ParseError:
                broken += 1
                continue
            for page in parsed:
                # A few decorative header/footer/caption blocks arrive without coordinates.
                # They cannot participate in geometry; dropping them changes no chunk text
                # because the same types are in DEFAULT_DROP_TYPES.
                positioned = tuple(block for block in page.blocks if block.bbox is not None)
                if not positioned:
                    continue
                pages.append(
                    PageFacts(
                        doc=record["doc"],
                        category=record.get("category", "?"),
                        page=page.index + 1,
                        blocks=positioned,
                        order=_geometric(positioned),
                        tokens=tuple(_tokens(tokenizer, block.text) for block in positioned),
                    )
                )
    return pages, broken


def _pct(part: int | float, whole: int | float) -> str:
    return f"{part / whole:.1%}" if whole else "n/a"


def _median_mad(values: list[int]) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    median = statistics.median(values)
    deviations = [abs(value - median) for value in values]
    return float(median), float(statistics.median(deviations))


def _page_document(page: PageFacts) -> Document:
    blocks = tuple(
        Block(
            id=f"b{position}",
            type=block.type,
            text=block.text,
            bbox=BBox(x0=block.bbox[0], y0=block.bbox[1], x1=block.bbox[2], y1=block.bbox[3]),
        )
        for position, block in enumerate(page.blocks)
    )
    return Document(
        id=f"{page.doc}:{page.page}",
        source="audit",
        content_hash="0",
        pages=(Page(index=0, blocks=blocks),),
    )


async def _coherence(
    pages: list[PageFacts], mode: str, max_tokens: int
) -> tuple[int, float, float]:
    """(chunks, mean contiguous runs per chunk, share of single-run chunks).

    A chunk is coherent when its blocks sit next to each other in reading order. Reordering
    cannot stop a chunk from spanning two columns, but it can stop the text from
    alternating between them, and that is what this counts.
    """
    chunker = LayoutChunker()
    await chunker.setup(LayoutSettings(reading_order=mode), {})
    chunks = 0
    runs = 0
    single = 0
    for page in pages:
        doc = _page_document(page)
        position = {f"b{index}": rank for rank, index in enumerate(page.order)}
        for chunk in await chunker.chunk(
            doc, ChunkOptions(max_tokens=max_tokens, overlap=0, min_tokens=0)
        ):
            sequence = [position[block_id] for block_id in chunk.block_ids]
            count = 1 + sum(1 for a, b in itertools.pairwise(sequence) if b != a + 1)
            chunks += 1
            runs += count
            single += count == 1
    return chunks, runs / max(1, chunks), single / max(1, chunks)


def _table_overhead(pages: list[PageFacts], tokenizer: Tokenizer) -> tuple[int, int]:
    markup = 0
    plain = 0
    for page in pages:
        for block in page.blocks:
            if block.type != "table":
                continue
            markup += _tokens(tokenizer, block.text)
            plain += _tokens(tokenizer, html.unescape(TAG_RE.sub(" ", block.text)))
    return markup, plain


def _report(pages: list[PageFacts], broken: int, tokenizer: Tokenizer, tolerance: float) -> str:
    lines: list[str] = []
    total_tokens = sum(page.total_tokens for page in pages)
    types: Counter[str] = Counter()
    type_tokens: dict[str, list[int]] = defaultdict(list)
    for page in pages:
        for block, tokens in zip(page.blocks, page.tokens, strict=True):
            types[block.type] += 1
            type_tokens[block.type].append(tokens)

    lines.append(f"pages: {len(pages)}, unreadable lines: {broken}")
    lines.append(f"blocks: {sum(types.values())}, tokens: {total_tokens}")

    page_med, page_mad = _median_mad([page.total_tokens for page in pages])
    collapse_limit = page_med + MAD_K * page_mad
    collapsed = [
        page
        for page in pages
        if page.dominant_share >= DOMINANT_SHARE and page.total_tokens > collapse_limit
    ]
    oversize = [page for page in pages if page.max_block_tokens > EMBED_CONTEXT]

    lines.append("")
    lines.append("## Reading order")
    lines.append(f"tolerance: {tolerance:.1%} of page height")
    classes = Counter(order_class(page, tolerance) for page in pages)
    for name in ("linear", "column-major", "mixed", "interleaved"):
        lines.append(f"  {name:12} {classes[name]:5} ({_pct(classes[name], len(pages))})")
    back_pages = sum(1 for page in pages if inversions(page, tolerance))
    lines.append(f"  pages with any backtrack: {back_pages} ({_pct(back_pages, len(pages))})")
    left = sum(jumps(page)[1] for page in pages)
    lines.append(f"  leftward column jumps: {left}")

    lines.append("")
    lines.append("## After geometric normalization")
    changed = [page for page in pages if page.order != tuple(range(len(page.blocks)))]
    moved = sum(1 for page in pages for position, rank in enumerate(page.order) if position != rank)
    total_blocks = sum(len(page.blocks) for page in pages)
    lines.append(f"  pages whose order changes: {len(changed)} ({_pct(len(changed), len(pages))})")
    lines.append(f"  blocks that move: {moved} ({_pct(moved, total_blocks)})")
    back_after = sum(1 for page in pages if inversions(page, tolerance, ordered=True))
    left_after = sum(jumps(page, ordered=True)[1] for page in pages)
    lines.append(
        f"  pages with any backtrack: {back_after}"
        f" ({_pct(back_after, len(pages))})  was {back_pages} ({_pct(back_pages, len(pages))})"
    )
    lines.append(f"  leftward column jumps: {left_after}  was {left}")
    lines.append("  note: a column transition is a legal backtrack, so this metric")
    lines.append("  only checks that nothing got worse; chunk coherence below is the real one")

    lines.append("")
    lines.append("## Sensitivity to the only parameter")
    for value in TOLERANCES:
        share = sum(1 for page in pages if inversions(page, value)) / max(1, len(pages))
        lines.append(f"  tolerance {value:5.1%}: pages with backtrack {share:6.1%}")

    lines.append("")
    lines.append("## Block collapse")
    lines.append(
        f"page tokens: median {page_med:.0f}, MAD {page_mad:.0f}, limit {collapse_limit:.0f}"
    )
    lines.append(
        f"pages where one block dominates: {len(collapsed)} ({_pct(len(collapsed), len(pages))})"
    )
    lines.append(f"pages with a block over the embedder limit {EMBED_CONTEXT}: {len(oversize)}")
    for page in sorted(collapsed, key=lambda p: p.max_block_tokens, reverse=True)[:10]:
        lines.append(
            f"  {page.max_block_tokens:6} tok  {page.doc} p{page.page}"
            f"  ({page.dominant_share:.0%} of page, {len(page.blocks)} blocks)"
        )

    lines.append("")
    lines.append("## Tokens per block type")
    for kind, count in types.most_common():
        values = sorted(type_tokens[kind])
        p95 = values[min(len(values) - 1, int(len(values) * 0.95))]
        lines.append(
            f"  {kind:12} {count:6}  median {statistics.median(values):5.0f}"
            f"  p95 {p95:5}  max {max(values):5}"
        )

    lines.append("")
    lines.append("## Boilerplate policy from the port defaults")
    dropped = sum(sum(type_tokens.get(kind, [])) for kind in DEFAULT_DROP_TYPES)
    lines.append(f"  drop_types={DEFAULT_DROP_TYPES}: {_pct(dropped, total_tokens)} of tokens")
    for kind, count in types.most_common():
        if kind in DEFAULT_DROP_TYPES:
            continue
        values = type_tokens[kind]
        empty = sum(1 for value in values if value == 0)
        lines.append(f"  kept {kind:12} {count:6} blocks, {sum(values):8} tok, empty {empty}")

    lines.append("")
    lines.append("## Per category (domain robustness)")
    lines.append(
        f"  {'category':14} {'pages':>6} {'back':>6} {'inter':>6} {'collapse':>8} {'tok/page':>9}"
    )
    by_category: dict[str, list[PageFacts]] = defaultdict(list)
    for page in pages:
        by_category[page.category].append(page)
    for category, items in sorted(by_category.items()):
        back = sum(1 for page in items if inversions(page, tolerance))
        inter = sum(1 for page in items if order_class(page, tolerance) == "interleaved")
        coll = sum(
            1
            for page in items
            if page.dominant_share >= DOMINANT_SHARE and page.total_tokens > collapse_limit
        )
        mean_tokens = sum(page.total_tokens for page in items) / len(items)
        lines.append(
            f"  {category:14} {len(items):6} {back:6} {inter:6} {coll:8} {mean_tokens:9.0f}"
        )

    markup, plain = _table_overhead(pages, tokenizer)
    lines.append("")
    lines.append("## Tables")
    lines.append(f"  html {markup} tok, text {plain} tok: +{_pct(markup - plain, plain)} markup")

    ratios = [
        len(block.text) / tokens
        for page in pages
        for block, tokens in zip(page.blocks, page.tokens, strict=True)
        if tokens > 0
    ]
    if ratios:
        lines.append(f"  chars per token: median {statistics.median(ratios):.2f}")
    return "\n".join(lines)


def _dump(path: Path, pages: list[PageFacts], tolerance: float) -> None:
    payload = {
        "pages": len(pages),
        "tolerance": tolerance,
        "order": dict(Counter(order_class(page, tolerance) for page in pages)),
        "worst_order": [
            {
                "doc": page.doc,
                "page": page.page,
                "backtracks": inversions(page, tolerance),
                "jumps": jumps(page)[0],
            }
            for page in sorted(pages, key=lambda p: inversions(p, tolerance), reverse=True)[:50]
        ],
        "collapse": [
            {"doc": page.doc, "page": page.page, "tokens": page.max_block_tokens}
            for page in pages
            if page.max_block_tokens > EMBED_CONTEXT
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


async def _coherence_section(pages: list[PageFacts]) -> str:
    lines: list[str] = []
    for budget in (300, 800):
        for mode in ("emission", "geometry"):
            total, mean_runs, single = await _coherence(pages, mode, budget)
            lines.append(
                f"  budget {budget:4}  {mode:8} chunks {total:6}"
                f"  runs/chunk {mean_runs:5.2f}  single-run {single:6.1%}"
            )
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", required=True)
    parser.add_argument("--tokenizer", required=True)
    parser.add_argument("--limit", type=int, default=None, help="documents to read")
    parser.add_argument("--y-tolerance", type=float, default=0.01)
    parser.add_argument("--dump", default="")
    args = parser.parse_args(argv)

    tokenizer = Tokenizer.from_file(args.tokenizer)
    pages, broken = _read_pages(Path(args.corpus).expanduser(), args.limit, tokenizer)
    print(_report(pages, broken, tokenizer, args.y_tolerance))
    print("")
    print("## Chunk coherence (runs of adjacent blocks inside a chunk)")
    print(anyio.run(_coherence_section, pages))
    if args.dump:
        _dump(Path(args.dump).expanduser(), pages, args.y_tolerance)
        print(f"\ndump: {args.dump}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
