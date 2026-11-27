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
from ocrrag_core.errors import PermanentError
from ocrrag_core.ports import Chunker
from ocrrag_core.types import BBox, Block, BlockType, Chunk, ChunkOptions, Document, Page
from ocrrag_plugin_chunker_layout import DEFAULT_DROP_TYPES, LayoutChunker, LayoutSettings
from ocrrag_plugin_chunker_layout._packing import _tail, _Unit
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
    # Tests assert exact token numbers, so unless a test names a tokenizer it opts into the one
    # counting mode that needs no file: an explicit `chars_per_token=4`.
    if "tokenizer_path" not in config and "chars_per_token" not in config:
        config["chars_per_token"] = 4.0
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


def _paged(texts: list[str], *, kind: BlockType = "table") -> Document:
    """One block per page, in the given order: the shape of a table continued across pages."""
    return Document(
        id="doc-paged",
        source="synthetic",
        content_hash="0",
        pages=tuple(
            Page(index=index, blocks=(Block(id=f"p{index}-b0", type=kind, text=text),))
            for index, text in enumerate(texts)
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


def test_port_is_structural() -> None:
    assert isinstance(LayoutChunker(), Chunker)
    assert not isinstance(object(), Chunker)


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


# --- tables and oversize blocks --------------------------------------------


def _tokens(text: str) -> int:
    """The chunker's fallback counter with the default `chars_per_token=4`."""
    return max(1, math.ceil(len(text) / 4))


def _table(rows: int) -> str:
    body = "".join(f"<tr><td>{index}</td><td>value {index}</td></tr>" for index in range(rows))
    return f"<table><thead><tr><th>id</th><th>name</th></tr></thead>{body}</table>"


@pytest.mark.parametrize("name", sorted(DOCUMENTS))
async def test_tables_are_never_lost(name: str) -> None:
    chunker = await _chunker()
    doc = DOCUMENTS[name]
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=64, overlap=0, min_tokens=0))

    tables = [block for page in doc.pages for block in page.blocks if block.type == "table"]
    assert tables, f"{name}: fixture must contain tables"
    for table in tables:
        owners = [chunk for chunk in chunks if table.id in chunk.block_ids]
        assert owners, f"{name}: table {table.id} disappeared"
        # A repeated header is whatever the parts share as a prefix — no mirror of the
        # production rule needed. A table split without a header shares nothing.
        header = _common_prefix([_cells(chunk.text) for chunk in owners])
        source = "".join(_cells(table.text)[len(header) :])
        seen = ""
        for chunk in owners:
            cells = _cells(chunk.text)
            if header and cells[: len(header)] == header:
                cells = cells[len(header) :]
            seen += "".join(cells)
        assert _squash(seen) == _squash(source), f"{name}: table {table.id} lost content"
        for chunk in owners:
            assert chunk.text.count("<tr") == chunk.text.count("</tr>"), "unbalanced row"
            assert not re.match(r"\s*</?t[dh]", chunk.text), "part starts inside a row"
    for chunk in chunks:
        assert _tokens(chunk.text) <= 64 + len(chunk.block_ids), "budget overrun"


def _cells(text: str) -> list[str]:
    return re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", text, re.S | re.I)


def _common_prefix(rows: list[list[str]]) -> list[str]:
    if not rows:
        return []
    prefix: list[str] = []
    for index, cell in enumerate(rows[0]):
        if any(len(row) <= index or row[index] != cell for row in rows[1:]):
            break
        prefix.append(cell)
    return prefix


def _squash(text: str) -> str:
    return re.sub(r"<[^>]*>|\s+", "", text)


async def test_oversize_table_is_split_by_rows_with_repeated_header() -> None:
    table = _table(rows=40)
    doc = _synthetic([table], kind="table")
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=60, overlap=0, min_tokens=0))

    assert len(chunks) > 1, "fixture must not fit in one chunk"
    for chunk in chunks:
        assert _tokens(chunk.text) <= 60
        assert chunk.text.startswith("<table><thead><tr><th>id</th><th>name</th></tr></thead>")
        assert chunk.text.endswith("</table>")
        # Rows are whole: every `<tr>` opens and closes exactly once in the part.
        assert chunk.text.count("<tr>") == chunk.text.count("</tr>")
        assert chunk.attrs["split"].startswith("p0-b0:")
    labels = [chunk.attrs["split"] for chunk in chunks]
    assert labels == [f"p0-b0:{index}/{len(chunks)}" for index in range(1, len(chunks) + 1)]

    rows = re.findall(r"<tr><td>\d+</td><td>value \d+</td></tr>", "\n".join(c.text for c in chunks))
    assert rows == re.findall(r"<tr><td>\d+</td><td>value \d+</td></tr>", table)


def _tags(text: str) -> list[str]:
    """Markup units in order: any difference means a tag was cut across parts."""
    return [unit for unit in re.findall(r"<[^>]*>|[^<]+", text) if unit.startswith("<")]


def _is_subsequence(expected: list[str], actual: list[str]) -> bool:
    """Every expected tag appears in `actual` in order; injected wrappers are allowed."""
    remaining = iter(actual)
    return all(any(tag == item for item in remaining) for tag in expected)


async def test_broken_cell_tag_does_not_drop_content() -> None:
    # `<tdrowspan=1>` has no space after the tag name: the cell regex cannot read it.
    # The row is over budget, so the cell path is the only structural option left.
    beta = "beta " * 60
    body = "".join(f"<tr><td>{index}</td><td>value {index}</td></tr>" for index in range(20))
    table = f"<table><tr><td>alpha</td><tdrowspan=1 colspan=1>{beta}</td></tr>{body}</table>"
    doc = _synthetic([table], kind="table")
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=40, overlap=0, min_tokens=0))

    assert len(chunks) > 1
    joined = "".join(chunk.text for chunk in chunks)
    assert joined.count("beta") == table.count("beta"), "an unreadable cell tag cost the cell"
    # The fallback reopens every fragment as a row, so the bytes differ by the wrapper only:
    # visible content and every source tag must still survive, in order, uncut.
    assert _squash(joined) == _squash(table), "the fallback lost content"
    assert _is_subsequence(_tags(table), _tags(joined)), "a tag was cut or lost"
    for chunk in chunks:
        assert _tokens(chunk.text) <= 40
        assert not re.match(r"\s*</?t[dh]", chunk.text), "part starts inside a row"


async def test_table_header_is_not_dropped_just_because_the_body_fits() -> None:
    # Without its header the body fits in one part; dropping the header would turn an
    # over-budget block into one smaller part, i.e. silently lose a row.
    header = "<tr><th>" + "header " * 30 + "</th></tr>"
    body = "<tr><td>" + "value " * 30 + "</td><tdrowspan=1>tail</td></tr>"
    table = f"<table>{header}{body}</table>"
    doc = _synthetic([table], kind="table")
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=60, overlap=0, min_tokens=0))

    assert len(chunks) > 1
    joined = "".join(chunk.text for chunk in chunks)
    assert _squash(joined) == _squash(table), "dropping the header loses a row"
    assert joined.count("header") == 30, "header text must survive exactly once"
    assert joined.count("tail") == 1, "the body row must survive"
    assert _is_subsequence(_tags(table), _tags(joined)), "a tag was cut or lost"
    for chunk in chunks:
        assert _tokens(chunk.text) <= 60


async def test_truncated_table_is_not_cut_inside_a_tag() -> None:
    # The model sometimes stops mid-table: no closing `</td>`, `</tr>` or `</table>`.
    table = "<table><tr><td>" + "value " * 120
    doc = _synthetic([table], kind="table")
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=30, overlap=0, min_tokens=0))

    assert len(chunks) > 1
    assert "".join(chunk.text for chunk in chunks) == table.strip(), "no text loss"
    assert [tag for chunk in chunks for tag in _tags(chunk.text)] == _tags(table)
    for chunk in chunks:
        assert _tokens(chunk.text) <= 30


async def test_td_rowspan_header_repeats_in_every_part() -> None:
    # nalog tables: the header is `<td rowspan="2">` and `<td colspan>`, without a `<th>`
    # in sight. The year labels live in the second header row, so both rows must repeat.
    first = (
        '<tr><td rowspan="2">Код строки</td><td rowspan="2">Код мероприятия</td>'
        '<td colspan="2">Потребность</td></tr>'
    )
    second = "<tr><td>2014</td><td>2015</td></tr>"
    body = "".join(
        f"<tr><td>{index}</td><td>item {index}</td><td>{index}</td><td>{index}</td></tr>"
        for index in range(30)
    )
    table = f"<table>{first}{second}{body}</table>"
    doc = _synthetic([table], kind="table")
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=180, overlap=0, min_tokens=0))

    assert len(chunks) > 2, "fixture must split"
    for chunk in chunks:
        assert chunk.text.startswith('<table><tr><td rowspan="2">Код строки</td>')
        assert "<td>2014</td><td>2015</td>" in chunk.text, "year labels must repeat"
        assert chunk.text.endswith("</table>")
        assert chunk.text.count("<tr") == chunk.text.count("</tr>")
    joined = "".join(chunk.text for chunk in chunks)
    for index in range(30):
        assert joined.count(f"item {index}<") == 1, f"row {index} lost or duplicated"
    assert joined.count("Код строки") == len(chunks), "header repeats once per part"


async def test_lone_span_cell_is_not_a_header() -> None:
    # vcot lists: the first data row has one empty `<td rowspan="N">` cell. Treating it as a
    # header would duplicate a data row into every part.
    first = '<tr><td rowspan="3">Гибщик судовой</td><td>утв. приказом</td></tr>'
    body = "".join(
        f"<tr><td>Профессия {index}</td><td>приказ {index}</td></tr>" for index in range(20)
    )
    table = f"<table>{first}{body}</table>"
    doc = _synthetic([table], kind="table")
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=40, overlap=0, min_tokens=0))

    assert len(chunks) > 2, "fixture must split"
    joined = "".join(chunk.text for chunk in chunks)
    assert joined.count("Гибщик судовой") == 1, "a data row was repeated as a header"
    assert joined.count("утв. приказом") == 1


async def test_unterminated_last_row_is_still_split_as_rows() -> None:
    # OCR drops the final `</tr>` before `</table>`. The table is still parseable, so it must
    # be split by rows with a valid wrapper instead of falling back to a mid-row tag cut.
    header = "<tr><th>id</th><th>name</th></tr>"
    body = "".join(f"<tr><td>{index}</td><td>value {index}</td></tr>" for index in range(12))
    dangling = "<tr><td>12</td><td>value 12</td>"
    table = f"<table>{header}{body}{dangling}</table>"
    doc = _synthetic([table], kind="table")
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=60, overlap=0, min_tokens=0))

    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.text.startswith("<table>"), "every part is a table"
        assert chunk.text.endswith("</table>")
        assert chunk.text.count("<tr") == chunk.text.count("</tr>"), "row left open"
        assert not re.match(r"\s*</?t[dh]", chunk.text), "part starts inside a row"
    joined = "".join(chunk.text for chunk in chunks)
    for index in range(13):
        assert joined.count(f"<td>{index}</td><td>value {index}</td>") == 1


async def test_oversized_cell_is_split_between_cells_not_inside_markup() -> None:
    huge = "word " * 120
    header = "<tr><th>id</th><th>name</th></tr>"
    row = f"<tr><td>1</td><td>{huge}</td></tr>"
    body = "".join(f"<tr><td>{index}</td><td>value {index}</td></tr>" for index in range(2, 12))
    table = f"<table>{header}{row}{body}</table>"
    doc = _synthetic([table], kind="table")
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=50, overlap=0, min_tokens=0))

    assert len(chunks) > 2
    for chunk in chunks:
        assert chunk.text.startswith("<table>")
        assert chunk.text.endswith("</table>")
        assert chunk.text.count("<tr") == chunk.text.count("</tr>")
        assert not re.match(r"\s*</?t[dh]", chunk.text)
    assert "".join(chunk.text for chunk in chunks).count("word") == 120


async def test_oversize_text_is_split_on_line_boundaries() -> None:
    line = "x" * 200
    text = "\n".join([line] * 20)
    doc = _synthetic([text])
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=100, overlap=0, min_tokens=0))

    assert len(chunks) > 1
    for chunk in chunks:
        assert _tokens(chunk.text) <= 100
        assert len(chunk.text.splitlines()) == 1, "one line per part at this budget"
    assert "".join(chunk.text for chunk in chunks) == text, "no text loss"
    assert [chunk.attrs["split"] for chunk in chunks] == [
        f"p0-b0:{index}/{len(chunks)}" for index in range(1, len(chunks) + 1)
    ]


async def test_oversize_text_without_breaks_falls_back_to_characters() -> None:
    text = "y" * 1000  # no line break, no word break
    doc = _synthetic([text])
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=50, overlap=0, min_tokens=0))

    assert len(chunks) > 1
    assert "".join(chunk.text for chunk in chunks) == text, "no text loss"
    for chunk in chunks:
        assert _tokens(chunk.text) <= 50


async def test_split_oversize_can_be_disabled() -> None:
    text = "\n".join(["z" * 200] * 5)
    doc = _synthetic([text])
    chunker = await _chunker(split_oversize=False)
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=60, overlap=0, min_tokens=0))

    assert len(chunks) == 1
    assert chunks[0].text == text
    assert chunks[0].attrs == {}


async def test_splitting_is_deterministic() -> None:
    doc = _synthetic([_table(rows=30), "\n".join(["q" * 300] * 3)])
    chunker = await _chunker()
    opts = ChunkOptions(max_tokens=80, overlap=0, min_tokens=0)

    first = await chunker.chunk(doc, opts)
    second = await chunker.chunk(doc, opts)
    assert [(chunk.id, chunk.text, chunk.attrs) for chunk in first] == [
        (chunk.id, chunk.text, chunk.attrs) for chunk in second
    ]


async def test_a_part_of_a_split_block_never_seeds_overlap() -> None:
    text = "\n".join(f"line-{index}-" + "w" * 200 for index in range(10))
    doc = _synthetic([text])
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=100, overlap=60, min_tokens=0))

    for left, right in pairwise(chunks):
        assert left.text.strip() not in right.text, "a fragment must not be repeated as overlap"


def test_tail_reports_an_overlap_it_could_not_fill() -> None:
    """A short overlap is counted, not silent: the counter is what the chunker logs."""
    plain = _Unit(page=0, block_id="a", text="x", tokens=10, kind="text")
    table = _Unit(page=0, block_id="b", text="t", tokens=1, kind="table")

    assert _tail([plain], 20) == ([plain], 0)
    # A table never serves as the overlap tail, so this boundary is short.
    assert _tail([plain, table], 20) == ([], 1)
    # Too big for the whole overlap: also counted.
    assert _tail([plain], 5) == ([], 1)


# --- budget ----------------------------------------------------------------


async def test_overlap_carries_whole_blocks() -> None:
    doc = _synthetic([_ten_tokens()] * 6)
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=30, overlap=10, min_tokens=0))

    # Two 40-char blocks plus the `\n` between them are 21 tokens; three are 31 > 30.
    assert [len(chunk.block_ids) for chunk in chunks] == [2, 2, 2, 2, 2]
    for left, right in pairwise(chunks):
        assert set(left.block_ids) & set(right.block_ids), "overlap must repeat blocks"


async def test_zero_overlap_is_clean_cut() -> None:
    doc = _synthetic([_ten_tokens()] * 6)
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=30, overlap=0, min_tokens=0))

    assert [len(chunk.block_ids) for chunk in chunks] == [2, 2, 2]
    for left, right in pairwise(chunks):
        assert not set(left.block_ids) & set(right.block_ids)


async def test_short_tail_that_would_break_budget_stays_alone() -> None:
    doc = _synthetic([_ten_tokens()] * 7)
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=30, overlap=0, min_tokens=25))

    # Gluing the tail would be 32 > 30: `min_tokens` is best-effort, the budget is not.
    assert [len(chunk.block_ids) for chunk in chunks] == [2, 2, 2, 1]


async def test_long_tail_kept_alone() -> None:
    doc = _synthetic([_ten_tokens()] * 7)
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=30, overlap=0, min_tokens=5))

    assert [len(chunk.block_ids) for chunk in chunks] == [2, 2, 2, 1]


async def test_chunk_spans_pages() -> None:
    doc = DOCUMENTS["finance"]
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=2000, overlap=0))
    assert chunks[0].page_from == 0
    assert chunks[0].page_to > chunks[0].page_from


# --- table continued across pages -----------------------------------------


async def test_repeated_header_from_the_next_page_is_dropped_once() -> None:
    header = "<tr><th>Код</th><th>Наименование</th></tr>"
    first = f"<table>{header}<tr><td>1</td><td>один</td></tr></table>"
    second = f"<table>{header}<tr><td>2</td><td>два</td></tr></table>"
    doc = _paged([first, second])
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=800, overlap=0, min_tokens=0))

    assert len(chunks) == 1, "fixture must keep both fragments in one chunk"
    assert chunks[0].text.count("<th>Код</th>") == 1, "the second header is duplicate markup"
    assert "один" in chunks[0].text, "a data row was lost"
    assert "два" in chunks[0].text, "a data row was lost"
    assert chunks[0].attrs["deduped_header_rows"] == "1"


async def test_a_chain_of_continuations_keeps_one_header() -> None:
    # Three fragments in one chunk: the second loses its header, and the third must still
    # be compared with the header that is visible above, not with the stripped second table.
    header = "<tr><th>Код</th><th>Наименование</th></tr>"
    fragments = [
        f"<table>{header}<tr><td>{index}</td><td>строка {index}</td></tr></table>"
        for index in range(3)
    ]
    doc = _paged(fragments)
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=800, overlap=0, min_tokens=0))

    assert len(chunks) == 1
    assert chunks[0].text.count("<th>Код</th>") == 1
    assert chunks[0].attrs["deduped_header_rows"] == "2"
    for index in range(3):
        assert f"строка {index}" in chunks[0].text


async def test_a_different_header_on_the_next_page_is_kept() -> None:
    first = (
        "<table><tr><th>Код</th><th>Наименование</th></tr><tr><td>1</td><td>один</td></tr></table>"
    )
    second = "<table><tr><th>Дата</th><th>Сумма</th></tr><tr><td>2</td><td>два</td></tr></table>"
    doc = _paged([first, second])
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=800, overlap=0, min_tokens=0))

    assert len(chunks) == 1
    assert chunks[0].text.count("<th>") == 4
    assert "deduped_header_rows" not in chunks[0].attrs


async def test_a_repeated_header_on_the_same_page_is_kept() -> None:
    # Two independent tables on one page are not a continuation: the second header stays.
    header = "<tr><th>Код</th><th>Наименование</th></tr>"
    first = f"<table>{header}<tr><td>1</td><td>один</td></tr></table>"
    second = f"<table>{header}<tr><td>2</td><td>два</td></tr></table>"
    doc = _synthetic([first, second], kind="table")
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=800, overlap=0, min_tokens=0))

    assert len(chunks) == 1
    assert chunks[0].text.count("<th>Код</th>") == 2
    assert "deduped_header_rows" not in chunks[0].attrs


async def test_a_repeated_header_in_a_separate_chunk_is_kept() -> None:
    header = "<tr><th>Код</th><th>Наименование</th></tr>"
    body = "".join(f"<tr><td>{index}</td><td>строка {index}</td></tr>" for index in range(40))
    first = f"<table>{header}{body}</table>"
    second = f"<table>{header}<tr><td>99</td><td>хвост</td></tr></table>"
    doc = _paged([first, second])
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=120, overlap=0, min_tokens=0))

    assert len(chunks) > 1
    last = chunks[-1]
    assert last.text.startswith("<table><tr><th>Код</th>"), "a separate chunk needs its header"


async def test_a_table_with_only_a_repeated_header_is_not_emptied() -> None:
    header = "<tr><th>Код</th><th>Наименование</th></tr>"
    first = f"<table>{header}<tr><td>1</td><td>один</td></tr></table>"
    second = f"<table>{header}</table>"
    doc = _paged([first, second])
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=800, overlap=0, min_tokens=0))

    assert len(chunks) == 1
    assert chunks[0].text.count("<th>Код</th>") == 2, "the only row of a table was removed"
    assert "deduped_header_rows" not in chunks[0].attrs


async def test_a_one_cell_repeated_row_is_not_a_header() -> None:
    first = "<table><tr><td>1</td></tr><tr><td>один</td></tr></table>"
    second = "<table><tr><td>1</td></tr><tr><td>два</td></tr></table>"
    doc = _paged([first, second])
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=800, overlap=0, min_tokens=0))

    assert len(chunks) == 1
    assert chunks[0].text.count("<td>1</td>") == 2, "a data cell was mistaken for a header"


async def test_full_width_header_is_still_recognised() -> None:
    first = "<table><tr><th>Ａ</th><th>B</th></tr><tr><td>1</td><td>один</td></tr></table>"
    second = "<table><tr><th>A</th><th>B</th></tr><tr><td>2</td><td>два</td></tr></table>"
    doc = _paged([first, second])
    chunker = await _chunker()
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=800, overlap=0, min_tokens=0))

    assert len(chunks) == 1
    assert chunks[0].attrs["deduped_header_rows"] == "1"


# --- tokens ----------------------------------------------------------------


async def test_fallback_token_budget_uses_chars_per_token() -> None:
    block = "x" * 100  # 100 chars -> 25 tokens at chars_per_token=4
    assert math.ceil(len(block) / 4.0) == 25
    doc = _synthetic([block] * 3)

    chunker = await _chunker(chars_per_token=4.0)
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=50, overlap=0, min_tokens=0))
    # 100 chars = 25 tokens, but two blocks plus the separator ceil to 51 > 50.
    assert [len(chunk.block_ids) for chunk in chunks] == [1, 1, 1]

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


async def test_missing_tokenizer_file_is_an_error(tmp_path: Path) -> None:
    absent = tmp_path / "absent.json"
    with pytest.raises(PermanentError) as raised:
        await _chunker(tokenizer_path=str(absent))
    assert str(absent) in str(raised.value)


async def test_no_tokenizer_and_no_chars_per_token_is_an_error() -> None:
    with pytest.raises(PermanentError) as raised:
        await _chunker(tokenizer_path="")
    message = str(raised.value)
    assert "chars_per_token" in message
    assert "tokenizer_path" in message


async def test_chars_per_token_alone_counts_by_characters() -> None:
    block = "x" * 100  # 100 chars -> 25 tokens at chars_per_token=4
    doc = _synthetic([block] * 3)
    chunker = await _chunker(chars_per_token=4.0)
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=50, overlap=0, min_tokens=0))
    assert [len(chunk.block_ids) for chunk in chunks] == [1, 1, 1]


async def test_unconfigured_chunker_refuses_to_count() -> None:
    chunker = LayoutChunker()
    doc = _synthetic([_ten_tokens()])
    with pytest.raises(PermanentError):
        await chunker.chunk(doc, ChunkOptions())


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


# --- what counts as boilerplate -------------------------------------------


def _header(page: int, text: str, *, kind: BlockType = "header") -> Page:
    return Page(index=page, blocks=(Block(id=f"p{page}-h", type=kind, text=text),))


def _two_pages(first: str, second: str, *, kind: BlockType = "header") -> Document:
    return Document(
        id="doc-boiler",
        source="synthetic",
        content_hash="0",
        pages=(_header(0, first, kind=kind), _header(1, second, kind=kind)),
    )


async def test_a_header_that_never_repeats_is_not_boilerplate() -> None:
    # A letterhead typed as `header` is not boilerplate: it says who issued the document.
    doc = _two_pages("Министерство образования и науки", "Приказ о скидках на обучение")
    default = await (await _chunker()).chunk(doc, ChunkOptions())
    assert _blocks_of(default) == set()

    chunker = await _chunker(drop_once_only=True)
    kept = await chunker.chunk(doc, ChunkOptions())
    assert _blocks_of(kept) == {"p0-h", "p1-h"}


async def test_a_running_foot_is_still_dropped() -> None:
    doc = _two_pages("Стр. 1", "Стр. 2", kind="footer")
    chunker = await _chunker(drop_once_only=True)
    assert await chunker.chunk(doc, ChunkOptions()) == []


async def test_a_long_repeated_header_survives_the_length_ceiling() -> None:
    # Repeats on both pages, but 200 characters is a block, not a running head.
    text = "Федеральное государственное автономное образовательное учреждение " * 3
    doc = _two_pages(text, text)
    chunker = await _chunker(drop_once_only=True)
    assert _blocks_of(await chunker.chunk(doc, ChunkOptions())) == {"p0-h", "p1-h"}

    shorter = text[:100]
    narrow = _two_pages(shorter, shorter)
    assert await (await _chunker(drop_once_only=True)).chunk(narrow, ChunkOptions()) == []


async def test_cut_without_boilerplate_orders_the_columns() -> None:
    """The banner is dropped anyway; keeping it out of the cut decides the order of the rest."""
    page = Page(
        index=0,
        blocks=(
            Block(id="L0", type="text", text="left top", bbox=BBox(x0=100, y0=100, x1=480, y1=300)),
            Block(
                id="R0", type="text", text="right top", bbox=BBox(x0=520, y0=120, x1=900, y1=320)
            ),
            Block(
                id="L1", type="text", text="left bottom", bbox=BBox(x0=100, y0=320, x1=480, y1=520)
            ),
            Block(
                id="R1", type="text", text="right bottom", bbox=BBox(x0=520, y0=340, x1=900, y1=540)
            ),
            Block(id="H", type="header", text="шапка", bbox=BBox(x0=100, y0=250, x1=900, y1=360)),
        ),
    )
    doc = Document(id="doc-cols", source="synthetic", content_hash="0", pages=(page,))

    default = await (await _chunker()).chunk(doc, ChunkOptions(max_tokens=200))
    assert [block_id for chunk in default for block_id in chunk.block_ids] == [
        "L0",
        "R0",
        "L1",
        "R1",
    ]

    wide = await (await _chunker(cut_without_boilerplate=True)).chunk(
        doc, ChunkOptions(max_tokens=200)
    )
    assert [block_id for chunk in wide for block_id in chunk.block_ids] == [
        "L0",
        "L1",
        "R0",
        "R1",
    ]


async def test_a_page_a_person_reordered_is_not_sorted_again() -> None:
    """The geometry rule rebuilds the order of a guess, not of somebody's edit (ADR-0044)."""
    # The list says «первая, вторая»; the geometry says the opposite, as a model's emission
    # order often does.
    blocks = (
        Block(id="a", type="text", text="первая строка", bbox=BBox(x0=0, y0=20, x1=10, y1=30)),
        Block(id="b", type="text", text="вторая строка", bbox=BBox(x0=0, y0=0, x1=10, y1=10)),
    )
    machine = Document(id="d", source="s", content_hash="h", pages=(Page(index=0, blocks=blocks),))
    human = Document(
        id="d", source="s", content_hash="h", pages=(Page(index=0, blocks=blocks, ordered=True),)
    )
    chunker = await _chunker()

    machine_text = " ".join(chunk.text for chunk in await chunker.chunk(machine, ChunkOptions()))
    human_text = " ".join(chunk.text for chunk in await chunker.chunk(human, ChunkOptions()))

    assert machine_text.index("вторая") < machine_text.index("первая"), "geometry wins by default"
    assert human_text.index("первая") < human_text.index("вторая"), "a person's order stands"


async def test_table_row_chunks_keep_one_row_and_expand_rowspan() -> None:
    table = (
        "<table><thead><tr><th>Показатель</th><th>Год</th><th>Сумма</th></tr></thead>"
        "<tbody>"
        '<tr><td rowspan="2">Ремонт</td><td>2023</td><td>10</td></tr>'
        "<tr><td>2024</td><td>20</td></tr>"
        "</tbody></table>"
    )
    doc = _synthetic([table], kind="table")
    chunker = await _chunker(table_row_chunks=True)
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=100, overlap=20, min_tokens=0))

    assert len(chunks) == 2
    assert ["Ремонт" in chunk.text for chunk in chunks] == [True, True]
    assert "2023" in chunks[0].text
    assert "10" in chunks[0].text
    assert "2024" in chunks[1].text
    assert "20" in chunks[1].text
    assert "2024" not in chunks[0].text
    assert "2023" not in chunks[1].text
    for chunk in chunks:
        assert "<thead><tr><th>Показатель</th><th>Год</th><th>Сумма</th></tr></thead>" in chunk.text
        assert chunk.text.count("<tr") == chunk.text.count("</tr>")
        assert chunk.attrs["split"].startswith("p0-b0:")
