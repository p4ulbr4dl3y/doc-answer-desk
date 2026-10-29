"""Worst chunks under a fixed policy: shortest, and most fragmented.

The grid says how a policy distributes sizes; this says what the tails look like. Two
rankings, both deterministic:

- `short` — smallest byte-for-byte rendered chunks (`min_tokens` is best-effort, so these
  are the leftovers the packer could not attach);
- `fragmented` — chunks carrying the most `attrs["split"]` labels, i.e. the ones the hard
  budget had to cut; tables are flagged because a cut table is the costliest failure.

    uv run python labs/chunker_worst.py \
      --corpus ~/work/corpus/distill-ocr/pages \
      --tokenizer ~/models/gguf/tokenizer-giga.json \
      --max-tokens 800 --overlap 120 \
      --dump docs/experiments/2026-10-29-chunker-worst.json
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import anyio
from corpus_io import read_corpus
from ocrrag_core.types import BlockType, Chunk, ChunkOptions, Document
from ocrrag_plugin_chunker_layout import LayoutChunker, LayoutSettings
from tokenizers import Tokenizer

PREVIEW = 110


@dataclass(frozen=True, slots=True)
class Item:
    document: str
    pages: str
    tokens: int
    parts: int
    table_parts: int
    types: str
    text: str


def _preview(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= PREVIEW else flat[: PREVIEW - 1] + "…"


def _types(chunk: Chunk, types: dict[str, BlockType]) -> list[BlockType]:
    return sorted({types[block_id] for block_id in chunk.block_ids if block_id in types})


def _parts(chunk: Chunk, types: dict[str, BlockType]) -> tuple[int, int]:
    labels = [label for label in chunk.attrs.get("split", "").split(",") if label]
    block_ids = [label.rsplit(":", 1)[0] for label in labels]
    return len(labels), sum(1 for block_id in block_ids if types.get(block_id) == "table")


async def _collect(
    documents: list[Document],
    tokenizer: Tokenizer,
    tokenizer_path: str,
    options: ChunkOptions,
) -> list[Item]:
    chunker = LayoutChunker()
    await chunker.setup(LayoutSettings(tokenizer_path=tokenizer_path), {})
    items: list[Item] = []
    for document in documents:
        types = {block.id: block.type for page in document.pages for block in page.blocks}
        for chunk in await chunker.chunk(document, options):
            tokens = len(tokenizer.encode(chunk.text, add_special_tokens=False).ids)
            parts, table_parts = _parts(chunk, types)
            pages = (
                str(chunk.page_from)
                if chunk.page_from == chunk.page_to
                else f"{chunk.page_from}-{chunk.page_to}"
            )
            items.append(
                Item(
                    document=document.source,
                    pages=pages,
                    tokens=tokens,
                    parts=parts,
                    table_parts=table_parts,
                    types="+".join(_types(chunk, types)),
                    text=_preview(chunk.text),
                )
            )
    return items


def _print(title: str, items: list[Item]) -> None:
    print(f"\n{title}")
    print(f"{'tokens':>6}  {'parts':>5}  {'table':>5}  {'pages':>7}  types / preview")
    for item in items:
        print(
            f"{item.tokens:6}  {item.parts:5}  {item.table_parts:5}  {item.pages:>7}  "
            f"{item.types} | {item.document} | {item.text}"
        )


async def _main(args: argparse.Namespace) -> int:
    tokenizer = Tokenizer.from_file(args.tokenizer)
    documents, broken = read_corpus(Path(args.corpus).expanduser(), args.limit)
    print(f"documents: {len(documents)}, pages dropped by parser: {broken}")
    options = ChunkOptions(
        max_tokens=args.max_tokens,
        overlap=min(args.overlap, args.max_tokens - 1),
        min_tokens=args.min_tokens,
    )
    items = await _collect(documents, tokenizer, args.tokenizer, options)
    short = sorted(items, key=lambda item: (item.tokens, item.document, item.pages))[: args.top]
    fragmented = sorted(items, key=lambda item: (-item.parts, -item.table_parts, -item.tokens))[
        : args.top
    ]
    print(f"chunks: {len(items)}; with split parts: {sum(1 for i in items if i.parts)}")
    _print(f"{len(short)} shortest chunks", short)
    _print(f"{len(fragmented)} most fragmented chunks", fragmented)
    if args.dump:
        target = Path(args.dump).expanduser()
        target.write_text(
            json.dumps(
                {
                    "options": options.model_dump(),
                    "short": [asdict(i) for i in short],
                    "fragmented": [asdict(i) for i in fragmented],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"\ndump: {target}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", required=True)
    parser.add_argument("--tokenizer", required=True)
    parser.add_argument("--max-tokens", type=int, default=800)
    parser.add_argument("--overlap", type=int, default=120)
    parser.add_argument("--min-tokens", type=int, default=24)
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--dump", default="")
    return anyio.run(_main, parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv[1:]))
