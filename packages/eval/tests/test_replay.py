"""Replay engine: geometry, ids, determinism and the corpus loader."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from ocrrag_core import ConfigError, OcrFailed, RawDoc
from ocrrag_core.conformance.ocr import check_ocr
from ocrrag_core.ports import PluginDeps
from ocrrag_eval import REPLAY_MEDIA_TYPE, ReplayOcr, ReplaySettings, load_corpus

DATA = Path(__file__).parent / "data"


def _raw(doc: str = "ecology__mnr-gov-ru__1-26-63c1f480") -> RawDoc:
    path = DATA / f"{doc}.jsonl"
    return RawDoc(uri=path.name, data=path.read_bytes(), media_type=REPLAY_MEDIA_TYPE)


async def _engine(**overrides: object) -> ReplayOcr:
    engine = ReplayOcr()
    await engine.setup(ReplaySettings.model_validate(overrides), PluginDeps())
    return engine


async def test_replay_passes_ocr_conformance() -> None:
    await check_ocr(await _engine(), [_raw()])


async def test_pages_and_blocks_come_from_the_record() -> None:
    raw = _raw()
    doc = await (await _engine()).to_document(raw)
    digest = hashlib.sha256(raw.data).hexdigest()
    header = json.loads(raw.data.splitlines()[0])

    assert doc.attrs["ocr"] == "replay"
    assert set(doc.attrs) == {"ocr"}, "the dataset is a stand-in for OCR, not a schema"
    assert doc.source_name.endswith(".pdf"), "the PDF name is the document's name, not the jsonl"
    assert doc.content_hash == digest, "the fetched bytes are the content identity"
    assert doc.id == digest[:16]
    assert doc.content_hash != header["doc_sha256"], (
        "a dataset header must not become the document identity"
    )
    assert doc.pages
    assert doc.pages[0].index == 0
    assert doc.pages[0].width == 1654
    assert doc.pages[0].height == 2338
    kinds = {block.type for page in doc.pages for block in page.blocks}
    assert {"header", "footer", "text"} & kinds
    for page in doc.pages:
        assert page.blocks, f"page {page.index} lost every block"
        for block in page.blocks:
            assert block.bbox is not None
            assert 0.0 <= block.bbox.x0 <= block.bbox.x1 <= page.width
            assert 0.0 <= block.bbox.y0 <= block.bbox.y1 <= page.height


async def test_truncated_page_is_rejected_when_required() -> None:
    rows = [json.loads(line) for line in _raw().data.decode().splitlines() if line.strip()]
    rows[1]["finish_reason"] = "length"
    broken = RawDoc(
        uri="broken.jsonl",
        data="\n".join(json.dumps(row, ensure_ascii=False) for row in rows).encode(),
        media_type=REPLAY_MEDIA_TYPE,
    )

    with pytest.raises(OcrFailed, match="stopped as 'length'"):
        await (await _engine()).to_document(broken)

    doc = await (await _engine(require_stop=False)).to_document(broken)
    assert len(doc.pages) == len(rows)


def _broken_page(point: int = 100) -> RawDoc:
    row = {
        "page": 1,
        "raw": "<BLOCK>text[0, 0, 10, 10]<FORK>первая<FORK>вторая",
        "finish_reason": "stop",
        "px": [point, point],
    }
    return RawDoc(
        uri="broken.jsonl",
        data=json.dumps(row, ensure_ascii=False).encode(),
        media_type=REPLAY_MEDIA_TYPE,
    )


async def test_a_malformed_page_is_recovered_and_the_repair_is_counted() -> None:
    doc = await (await _engine()).to_document(_broken_page())

    assert len(doc.pages) == 1
    assert doc.pages[0].blocks[0].text == "первая\nвторая"
    assert doc.attrs == {"ocr": "replay", "extra_forks": "1"}


async def test_an_unknown_label_is_counted_but_the_text_is_kept() -> None:
    row = {
        "page": 1,
        "raw": "<BLOCK>stamp[0, 0, 10, 10]<FORK>печать",
        "finish_reason": "stop",
        "px": [100, 100],
    }
    raw = RawDoc(
        uri="labels.jsonl",
        data=json.dumps(row, ensure_ascii=False).encode(),
        media_type=REPLAY_MEDIA_TYPE,
    )

    doc = await (await _engine()).to_document(raw)

    assert doc.pages[0].blocks[0].type == "other"
    assert doc.pages[0].blocks[0].text == "печать"
    assert doc.attrs == {"ocr": "replay", "unknown_labels": "1"}


async def test_strict_parse_skips_the_same_page_and_counts_it() -> None:
    doc = await (await _engine(strict_parse=True, skip_broken=True)).to_document(_broken_page())

    assert doc.pages == ()
    assert doc.attrs == {"ocr": "replay", "skipped_pages": "1"}


async def test_foreign_media_type_is_refused() -> None:
    raw = RawDoc(uri="x.pdf", data=b"%PDF-1.7", media_type="application/pdf")

    with pytest.raises(OcrFailed, match="replay reads"):
        await (await _engine()).to_document(raw)


async def test_corpus_loader_reads_documents() -> None:
    docs = load_corpus(DATA)

    assert len(docs) >= 2, "the CI corpus must cover more than one document"
    assert [doc.doc_id for doc in docs] == sorted(doc.doc_id for doc in docs)
    assert all(doc.pages > 0 and doc.content_hash for doc in docs)
    assert len(load_corpus(DATA, limit=1)) == 1


def test_corpus_loader_reports_a_missing_directory(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="does not exist"):
        load_corpus(tmp_path / "nope")


def test_corpus_loader_rejects_a_non_positive_limit() -> None:
    with pytest.raises(ConfigError, match="limit must be >= 1"):
        load_corpus(DATA, limit=0)


async def test_markup_beside_the_bytes_makes_the_file_the_document(tmp_path: Path) -> None:
    """A recording can describe real bytes: then the PDF is the document and the raster exists."""
    markup = tmp_path / "markup"
    markup.mkdir()
    (markup / "ecology__mnr-gov-ru__1-26-63c1f480.jsonl").write_bytes(
        (DATA / "ecology__mnr-gov-ru__1-26-63c1f480.jsonl").read_bytes()
    )
    pdf = b"%PDF-1.7\n" + bytes(range(256)) * 4
    raw = RawDoc(
        uri="ecology__mnr-gov-ru__1-26-63c1f480.pdf", data=pdf, media_type="application/pdf"
    )

    doc = await (await _engine(markup_dir=str(markup))).to_document(raw)

    digest = hashlib.sha256(pdf).hexdigest()
    assert doc.id == digest[:16]
    assert doc.content_hash == digest, "the identity is the bytes a reader can open"
    assert doc.source == raw.uri
    assert doc.media_type == "application/pdf", "a client decides it is looking at a scan by this"
    assert doc.source_name.endswith(".pdf")
    assert doc.pages
    assert doc.pages[0].blocks
    assert set(doc.attrs) == {"ocr"}


async def test_a_missing_recording_names_the_path(tmp_path: Path) -> None:
    raw = RawDoc(uri="orphan.pdf", data=b"%PDF-1.7", media_type="application/pdf")

    with pytest.raises(OcrFailed, match="no recording at"):
        await (await _engine(markup_dir=str(tmp_path))).to_document(raw)


async def test_real_bytes_without_a_markup_dir_are_refused(tmp_path: Path) -> None:
    raw = RawDoc(uri="x.pdf", data=b"%PDF-1.7", media_type="application/pdf")

    with pytest.raises(OcrFailed, match="set markup_dir"):
        await (await _engine()).to_document(raw)
