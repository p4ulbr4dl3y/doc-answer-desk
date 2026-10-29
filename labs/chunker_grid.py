"""Chunker grid: run configurations over the recorded corpus and score them.

The metric is *span recovery*: take a text span from inside a chunk, embed it, search the
whole corpus, and ask whether the chunk that contains the span came back first. It needs
no human labels, and it measures exactly the chunker property that matters — whether
content that belongs together survives the boundary.

It cannot be fully trusted alone: tiny chunks win trivially, so the table also prints
shared counters (chunks, tokens per chunk, orphan share). Read it as A/B, not as a
quality score.

Usage (server for the embedder must be running):
    llama-server -m giga-q8_0.gguf --embeddings --pooling mean -c 8192 -np 1 --port 8098
    uv run python labs/chunker_grid.py --corpus ~/work/corpus/distill-ocr/pages --limit 25
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import random
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import anyio
from ocrrag_core import Chunk, ChunkOptions, Document
from ocrrag_eval import REPLAY_MEDIA_TYPE, ReplayOcr, ReplaySettings, load_corpus
from ocrrag_plugin_chunker_layout import LayoutChunker, LayoutSettings
from ocrrag_plugin_embed_llamacpp import GigaEmbedder, GigaSettings

SENTENCE = re.compile(r"[^.!?\n]{40,400}[.!?]", re.UNICODE)


@dataclass(frozen=True)
class Variant:
    name: str
    opts: ChunkOptions
    settings: LayoutSettings


def _variants(tokenizer: str) -> list[Variant]:
    knobs = {
        "max_tokens": (300, 500, 800),
        "overlap": (0, 60, 120),
        "drop_types": (("header", "footer", "page_number"), ()),
    }
    variants: list[Variant] = []
    for max_tokens, overlap, drop in itertools.product(
        knobs["max_tokens"], knobs["overlap"], knobs["drop_types"]
    ):
        keep = "keep-all" if not drop else "no-boilerplate"
        variants.append(
            Variant(
                name=f"{max_tokens}/{overlap}/{keep}",
                opts=ChunkOptions(max_tokens=max_tokens, overlap=overlap),
                settings=LayoutSettings(drop_types=drop, tokenizer_path=tokenizer),
            )
        )
    return variants


async def _documents(corpus: Path, limit: int) -> list[Document]:
    engine = ReplayOcr()
    await engine.setup(ReplaySettings(skip_broken=True), {})
    docs = []
    for item in load_corpus(corpus, limit=limit):
        from ocrrag_core import RawDoc

        docs.append(
            await engine.to_document(
                RawDoc(uri=item.uri, data=item.data, media_type=REPLAY_MEDIA_TYPE)
            )
        )
    return docs


async def _chunks(variant: Variant, docs: list[Document]) -> list[Chunk]:
    chunker = LayoutChunker()
    await chunker.setup(variant.settings, {})
    try:
        return [chunk for doc in docs for chunk in await chunker.chunk(doc, variant.opts)]
    finally:
        await chunker.aclose()


def _needles(chunks: list[Chunk], per_chunk: int, seed: int) -> list[tuple[int, str]]:
    """(owner index, sentence) pairs: a span that sits inside exactly one chunk."""
    rng = random.Random(seed)
    out: list[tuple[int, str]] = []
    for index, chunk in enumerate(chunks):
        found = SENTENCE.findall(chunk.text)
        if not found:
            continue
        rng.shuffle(found)
        for sentence in found[:per_chunk]:
            out.append((index, sentence.strip()))
    return out


def _cosine(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


@dataclass
class Score:
    variant: str
    chunks: int
    tokens_mean: int
    orphans: float
    at1: float
    at5: float


async def _score(
    variant: Variant,
    chunks: list[Chunk],
    embedder: GigaEmbedder,
    *,
    needles_per_chunk: int,
    seed: int,
) -> Score:
    pairs = _needles(chunks, needles_per_chunk, seed)
    if not pairs:
        return Score(variant.name, len(chunks), 0, 0.0, 0.0, 0.0)

    chunk_vectors = await embedder.embed(
        [c.text for c in chunks], opts=_embed_opts(), kind="document"
    )
    spans = [span for _, span in pairs]
    needle_vectors = await embedder.embed(spans, opts=_embed_opts(), kind="document")

    hits1 = hits5 = 0
    for (owner, _), needle in zip(pairs, needle_vectors, strict=True):
        scored = sorted(
            ((_cosine(needle, vector), index) for index, vector in enumerate(chunk_vectors)),
            reverse=True,
        )
        top = [index for _, index in scored[:5]]
        hits1 += top[0] == owner
        hits5 += owner in top

    orphan_share = sum(1 for c in chunks if len(c.text) < 200) / len(chunks)
    tokens = [len(c.text) / 4.0 for c in chunks]
    return Score(
        variant=variant.name,
        chunks=len(chunks),
        tokens_mean=round(sum(tokens) / len(tokens)),
        orphans=orphan_share,
        at1=hits1 / len(pairs),
        at5=hits5 / len(pairs),
    )


def _embed_opts() -> object:
    from ocrrag_core import EmbedOptions

    return EmbedOptions(batch=32)


async def _main(args: argparse.Namespace) -> int:
    corpus = Path(args.corpus).expanduser()
    docs = await _documents(corpus, args.limit)
    print(f"corpus: {len(docs)} documents, {sum(len(d.pages) for d in docs)} pages")

    embedder = GigaEmbedder()
    await embedder.setup(GigaSettings(base_url=args.embed_base_url), {})

    scores: list[Score] = []
    try:
        for variant in _variants(args.tokenizer):
            chunks = await _chunks(variant, docs)
            score = await _score(
                variant,
                chunks,
                embedder,
                needles_per_chunk=args.needles,
                seed=args.seed,
            )
            scores.append(score)
            print(
                f"{score.variant:>26}  chunks={score.chunks:>5}  tok={score.tokens_mean:>4}"
                f"  orphan={score.orphans:>5.2f}  @1={score.at1:>5.3f}  @5={score.at5:>5.3f}",
                flush=True,
            )
    finally:
        await embedder.aclose()

    best = max(scores, key=lambda s: (s.at5, -s.chunks))
    print(f"\nbest by @5: {best.variant} (@1={best.at1:.3f}, @5={best.at5:.3f})")
    if args.dump:
        await anyio.to_thread.run_sync(_dump, args.dump, scores)
    return 0


def _dump(path: str, scores: list[Score]) -> None:
    Path(path).write_text(
        json.dumps([score.__dict__ for score in scores], ensure_ascii=False, indent=2)
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="chunker grid over a recorded OCR corpus")
    parser.add_argument("--corpus", required=True, help="directory with *.jsonl pages")
    parser.add_argument("--limit", type=int, default=20, help="documents to use")
    parser.add_argument("--needles", type=int, default=2, help="spans sampled per chunk")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--embed-base-url", default="http://127.0.0.1:8098")
    parser.add_argument("--tokenizer", default="", help="tokenizer.json for exact counting")
    parser.add_argument("--dump", default="", help="write the score table as JSON")
    return parser


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(_parser().parse_args())))


__all__ = ["Score", "Variant", "_needles", "_score", "_variants"]
