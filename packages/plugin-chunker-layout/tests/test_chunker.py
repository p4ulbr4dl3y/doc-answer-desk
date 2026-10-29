"""Layout chunker: conformance, boilerplate drop, table safety, budget rules, ids."""

from __future__ import annotations

import json
import math
import re
from itertools import pairwise
from pathlib import Path
from typing import cast

import pytest
from ocrrag_core.conformance.chunker import check_chunker
from ocrrag_core.types import BBox, Block, BlockType, Chunk, ChunkOptions, Document, Page
from ocrrag_plugin_chunker_layout import DEFAULT_DROP_TYPES, LayoutChunker, LayoutSettings
from pydantic import ValidationError
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace

DATA = Path(__file__).parent / "data" / "ocr_pages.jsonl"

# `<BLOCK>kind[<LEVELn>][x0, y0, x1, y1]<FORK>text` repeated; text runs to the next block.
_BLOCK_RE = re.compile(
    r"<BLOCK>(?P<kind>[a-z_]+)(?:<LEVEL\d+>)?\[(?P<box>[^\]]*)\]<FORK>(?P<text>.*?)(?=<BLOCK>|\Z)",
    re.S,
)
# Raw OCR labels that map onto the closed IR `BlockType`; boilerplate labels have no alias.
_IR_ALIASES = {
    "image": "figure",
    "image_caption": "other",
    "equation": "formula",
    "page_footnote": "other",
}
_IR_TYPES = {"text", "title", "table", "figure", "formula", "list", "other"}


def _parse_bbox(raw: str) -> BBox | None:
    parts = [part.strip() for part in raw.split(",")]
    if len(parts) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(part) for part in parts)
    except ValueError:
        return None
    return BBox(x0=x0, y0=y0, x1=x1, y1=y1)


def _blocks(raw: str, page_index: int) -> tuple[Block, ...]:
    blocks: list[Block] = []
    for position, match in enumerate(_BLOCK_RE.finditer(raw)):
        kind = match["kind"]
        block_id = f"p{page_index}-b{position}"
        text = match["text"].strip()
        bbox = _parse_bbox(match["box"])
        if kind in _IR_TYPES:
            blocks.append(Block(id=block_id, type=cast("BlockType", kind), text=text, bbox=bbox))
        elif kind in _IR_ALIASES:
            blocks.append(
                Block(id=block_id, type=cast("BlockType", _IR_ALIASES[kind]), text=text, bbox=bbox)
            )
        else:
            # `header`/`footer`/`page_number` are OCR labels with no IR type yet. The chunker
            # must still drop them, so the fixture carries the raw label past validation.
            blocks.append(
                Block.model_construct(id=block_id, type=kind, text=text, bbox=bbox, confidence=1.0)
            )
    return tuple(blocks)


def _documents() -> dict[str, Document]:
    """Real OCR pages from `tests/data`, grouped per source document."""
    rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line]
    grouped: dict[str, list[dict[str, object]]] = {}
    for row in rows:
        grouped.setdefault(str(row["doc"]), []).append(row)

    documents: dict[str, Document] = {}
    for name, pages in grouped.items():
        ordered = sorted(pages, key=lambda item: int(cast(int, item["page"])))
        documents[name.split("__")[0]] = Document(
            id=str(ordered[0]["doc_sha256"])[:16],
            source=name,
            content_hash=str(ordered[0]["doc_sha256"]),
            pages=tuple(
                Page(index=position, blocks=_blocks(str(page["raw"]), position))
                for position, page in enumerate(ordered)
            ),
        )
    return documents


DOCUMENTS = _documents()


async def _chunker(**config: object) -> LayoutChunker:
    chunker = LayoutChunker()
    await chunker.setup(LayoutSettings(**config), {})
    return chunker


def _blocks_of(chunks: list[Chunk]) -> set[str]:
    return {block_id for chunk in chunks for block_id in chunk.block_ids}


def _surviving(doc: Document) -> set[str]:
    """Ids of blocks that must survive: non-empty and not boilerplate."""
    return {
        block.id
        for page in doc.pages
        for block in page.blocks
        if block.text.strip() and block.type not in DEFAULT_DROP_TYPES
    }


def _synthetic(
    texts: list[str], *, kind: BlockType = "text", document_id: str = "doc-1"
) -> Document:
    """One page per document, one block per text."""
    return Document(
        id=document_id,
        source="synthetic",
        content_hash="0",
        pages=(
            Page(
                index=0,
                blocks=tuple(
                    Block(id=f"p0-b{offset}", type=kind, text=text)
                    for offset, text in enumerate(texts)
                ),
            ),
        ),
    )


def _ten_tokens() -> str:
    """40 chars -> exactly 10 tokens with the default `chars_per_token=4`."""
    return "x" * 40


# --- conformance -----------------------------------------------------------


@pytest.mark.parametrize("name", sorted(DOCUMENTS))
async def test_conformance_on_real_pages(name: str) -> None:
    chunker = await _chunker()
    doc = DOCUMENTS[name]
    await check_chunker(chunker, doc)
    await check_chunker(chunker, doc, ChunkOptions(max_tokens=120, overlap=20, min_tokens=10))


async def test_empty_document_yields_nothing() -> None:
    chunker = await _chunker()
    empty = Document(id="d", source="s", content_hash="0")
    assert await chunker.chunk(empty, ChunkOptions()) == []


def test_settings_are_closed_and_positive() -> None:
    with pytest.raises(ValidationError):
        LayoutSettings.model_validate({"unknown": 1})
    with pytest.raises(ValidationError):
        LayoutSettings.model_validate({"chars_per_token": 0})


# --- boilerplate -----------------------------------------------------------


async def test_boilerplate_dropped_by_default() -> None:
    doc = DOCUMENTS["finance"]
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions())

    boilerplate = {
        block.id for page in doc.pages for block in page.blocks if block.type in DEFAULT_DROP_TYPES
    }
    assert boilerplate, "fixture must contain header/footer/page_number blocks"
    assert not boilerplate & _blocks_of(chunks)
    assert _blocks_of(chunks) == _surviving(doc)
    for chunk in chunks:
        assert chunk.text == chunk.text.strip()


async def test_drop_types_is_configurable() -> None:
    doc = DOCUMENTS["finance"]
    chunker = await _chunker(drop_types=("title", "table"))
    chunks = await chunker.chunk(doc, ChunkOptions())

    titles_or_tables = {
        block.id for page in doc.pages for block in page.blocks if block.type in ("title", "table")
    }
    assert titles_or_tables
    assert not titles_or_tables & _blocks_of(chunks)
    # headers/footers are no longer dropped: they are part of the text now
    boilerplate = {
        block.id for page in doc.pages for block in page.blocks if block.type in DEFAULT_DROP_TYPES
    }
    assert boilerplate
    assert boilerplate <= _blocks_of(chunks)


# --- tables ----------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(DOCUMENTS))
async def test_table_never_cut(name: str) -> None:
    chunker = await _chunker()
    doc = DOCUMENTS[name]
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=64, overlap=16))

    tables = [block for page in doc.pages for block in page.blocks if block.type == "table"]
    assert tables, f"{name}: fixture must contain tables"
    for table in tables:
        owners = [chunk for chunk in chunks if table.id in chunk.block_ids]
        assert len(owners) == 1, f"{name}: table {table.id} appears in {len(owners)} chunks"
        assert table.text.strip() in owners[0].text


# --- budget ----------------------------------------------------------------


async def test_overlap_carries_whole_blocks() -> None:
    doc = _synthetic([_ten_tokens()] * 6)
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=30, overlap=10, min_tokens=0))

    assert [len(chunk.block_ids) for chunk in chunks] == [3, 3, 2]
    for left, right in pairwise(chunks):
        assert set(left.block_ids) & set(right.block_ids), "overlap must repeat blocks"


async def test_zero_overlap_is_clean_cut() -> None:
    doc = _synthetic([_ten_tokens()] * 6)
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=30, overlap=0, min_tokens=0))

    assert [len(chunk.block_ids) for chunk in chunks] == [3, 3]
    for left, right in pairwise(chunks):
        assert not set(left.block_ids) & set(right.block_ids)


async def test_short_tail_is_glued_to_previous_chunk() -> None:
    doc = _synthetic([_ten_tokens()] * 7)
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=30, overlap=0, min_tokens=25))

    assert [len(chunk.block_ids) for chunk in chunks] == [3, 4]
    assert len(set(chunks[-1].block_ids)) == len(chunks[-1].block_ids), "no duplicated block ids"


async def test_long_tail_kept_alone() -> None:
    doc = _synthetic([_ten_tokens()] * 7)
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=30, overlap=0, min_tokens=5))

    assert [len(chunk.block_ids) for chunk in chunks] == [3, 3, 1]


async def test_chunk_spans_pages() -> None:
    doc = DOCUMENTS["finance"]
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=2000, overlap=0))
    assert chunks[0].page_from == 0
    assert chunks[0].page_to > chunks[0].page_from


# --- tokens ----------------------------------------------------------------


async def test_fallback_token_budget_uses_chars_per_token() -> None:
    block = "x" * 100  # 100 chars -> 25 tokens at chars_per_token=4
    assert math.ceil(len(block) / 4.0) == 25
    doc = _synthetic([block] * 3)

    chunker = await _chunker(chars_per_token=4.0)
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=50, overlap=0, min_tokens=0))
    assert [len(chunk.block_ids) for chunk in chunks] == [2, 1]

    coarse = await _chunker(chars_per_token=40.0)
    merged = await coarse.chunk(doc, ChunkOptions(max_tokens=50, overlap=0, min_tokens=0))
    assert len(merged) == 1


async def test_exact_tokenizer_budget(tmp_path: Path) -> None:
    path = tmp_path / "tokenizer.json"
    tokenizer = Tokenizer(WordLevel({"[UNK]": 0, "слов": 1}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = Whitespace()
    tokenizer.save(str(path))

    doc = _synthetic([" ".join(["слов"] * 3)] * 5)
    chunker = await _chunker(tokenizer_path=str(path))
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=6, overlap=0, min_tokens=0))

    assert [len(chunk.block_ids) for chunk in chunks] == [2, 2, 1]
    for chunk in chunks:
        assert len(chunk.text.split()) <= 6


async def test_missing_tokenizer_file_falls_back(tmp_path: Path) -> None:
    chunker = await _chunker(tokenizer_path=str(tmp_path / "absent.json"))
    doc = _synthetic([_ten_tokens()] * 3)
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=20, overlap=0, min_tokens=0))
    assert [len(chunk.block_ids) for chunk in chunks] == [2, 1]


# --- ids and determinism ---------------------------------------------------


async def test_ids_are_stable_and_ordered() -> None:
    doc = DOCUMENTS["education"]
    chunker = await _chunker()
    opts = ChunkOptions(max_tokens=200, overlap=40)

    first = await chunker.chunk(doc, opts)
    second = await chunker.chunk(doc, opts)
    assert [chunk.id for chunk in first] == [chunk.id for chunk in second]
    assert [chunk.order for chunk in first] == list(range(len(first)))
    for chunk in first:
        assert len(chunk.id) == 16
        assert all(character in "0123456789abcdef" for character in chunk.id)
        assert chunk.document_id == doc.id

    renamed = await chunker.chunk(doc.model_copy(update={"id": "another"}), opts)
    assert [chunk.id for chunk in renamed] != [chunk.id for chunk in first]
