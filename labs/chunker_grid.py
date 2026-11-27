"""Chunker grid on the recorded OCR corpus: exact tokens, budget, coverage, orphans.

The corpus is a reference for how the OCR model behaves on varied documents, not a target to
tune constants against. Every number here is a property of a *policy*, measured with the
embedder's tokenizer, so the same grid can be rerun on another corpus.

    uv run python labs/chunker_grid.py \
      --corpus ~/work/corpus/distill-ocr/pages \
      --tokenizer ~/models/gguf/tokenizer-giga.json \
      --dump docs/experiments/2026-10-29-chunker-grid.json
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import anyio
from corpus_io import read_corpus
from ocrrag_core.types import Block, ChunkOptions, Document
from ocrrag_plugin_chunker_layout import DEFAULT_DROP_TYPES, LayoutChunker, LayoutSettings
from tokenizers import Tokenizer


@dataclass(frozen=True, slots=True)
class Row:
    max_tokens: int
    overlap: int
    split_oversize: bool
    chunks: int
    over_budget: int
    p50: int
    p95: int
    p99: int
    largest: int
    orphan_chunks: int
    split_chunks: int
    part_labels: int
    coverage: float
    duplication: float


def _tokens(tokenizer: Tokenizer, text: str) -> int:
    return len(tokenizer.encode(text, add_special_tokens=False).ids)


def _keep(block: Block) -> bool:
    return bool(block.text.strip()) and block.type not in DEFAULT_DROP_TYPES


def _percentile(values: list[int], share: float) -> int:
    if not values:
        return 0
    return values[min(len(values) - 1, int(len(values) * share))]


async def _run(
    documents: list[Document],
    tokenizer: Tokenizer,
    settings: LayoutSettings,
    options: ChunkOptions,
    split_oversize: bool,
) -> Row:
    chunker = LayoutChunker()
    await chunker.setup(settings.model_copy(update={"split_oversize": split_oversize}), {})
    sizes: list[int] = []
    chunks_total = 0
    over = 0
    orphans = 0
    split_chunks = 0
    labels = 0
    covered = 0
    source_tokens = 0
    chunk_tokens = 0
    for document in documents:
        source = {
            f"{document.id}:{block.id}": _tokens(tokenizer, block.text)
            for page in document.pages
            for block in page.blocks
            if _keep(block)
        }
        source_tokens += sum(source.values())
        seen: set[str] = set()
        for chunk in await chunker.chunk(document, options):
            size = _tokens(tokenizer, chunk.text)
            sizes.append(size)
            chunks_total += 1
            chunk_tokens += size
            over += size > options.max_tokens
            orphans += size < options.min_tokens
            if "split" in chunk.attrs:
                split_chunks += 1
                labels += len(chunk.attrs["split"].split(","))
            seen.update(f"{document.id}:{block_id}" for block_id in chunk.block_ids)
        covered += len(seen & set(source))
    sizes.sort()
    kept = sum(
        1
        for document in documents
        for page in document.pages
        for block in page.blocks
        if _keep(block)
    )
    return Row(
        max_tokens=options.max_tokens,
        overlap=options.overlap,
        split_oversize=split_oversize,
        chunks=chunks_total,
        over_budget=over,
        p50=_percentile(sizes, 0.50),
        p95=_percentile(sizes, 0.95),
        p99=_percentile(sizes, 0.99),
        largest=sizes[-1] if sizes else 0,
        orphan_chunks=orphans,
        split_chunks=split_chunks,
        part_labels=labels,
        coverage=covered / kept if kept else 1.0,
        duplication=chunk_tokens / source_tokens if source_tokens else 1.0,
    )


def _table(rows: list[Row]) -> str:
    header = (
        "budget overlap split  chunks  over  p50  p95  p99  max  orphan  split-chunks"
        "  parts  coverage  dup"
    )
    lines = [header]
    for row in rows:
        lines.append(
            f"{row.max_tokens:6} {row.overlap:7} {row.split_oversize!s:5} "
            f"{row.chunks:7} {row.over_budget:5} {row.p50:4} {row.p95:4} {row.p99:4} "
            f"{row.largest:4} {row.orphan_chunks:7} {row.split_chunks:13} {row.part_labels:6} "
            f"{row.coverage:9.4f} {row.duplication:5.2f}"
        )
    return "\n".join(lines)


def _ints(raw: str) -> list[int]:
    return [int(part) for part in raw.split(",") if part]


async def _main(args: argparse.Namespace) -> int:
    tokenizer = Tokenizer.from_file(args.tokenizer)
    documents, broken = read_corpus(Path(args.corpus).expanduser(), args.limit)
    print(f"documents: {len(documents)}, pages dropped by parser: {broken}")
    settings = LayoutSettings(tokenizer_path=args.tokenizer)
    rows: list[Row] = []
    modes = [True, False] if args.legacy else [True]
    for budget in _ints(args.budgets):
        for overlap in _ints(args.overlaps):
            for split_oversize in modes:
                options = ChunkOptions(
                    max_tokens=budget, overlap=min(overlap, budget - 1), min_tokens=args.min_tokens
                )
                rows.append(await _run(documents, tokenizer, settings, options, split_oversize))
                print(f"done budget={budget} overlap={overlap} split={split_oversize}", flush=True)
    print("")
    print(_table(rows))
    if args.dump:
        target = Path(args.dump).expanduser()
        target.write_text(
            json.dumps([asdict(row) for row in rows], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\ndump: {target}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", required=True)
    parser.add_argument("--tokenizer", required=True)
    parser.add_argument("--budgets", default="300,500,800,1200")
    parser.add_argument("--overlaps", default="0,60,120")
    parser.add_argument("--min-tokens", type=int, default=24)
    parser.add_argument("--legacy", action="store_true", help="also run split_oversize=False")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--dump", default="")
    return anyio.run(_main, parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv[1:]))
