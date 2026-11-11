"""Engine behaviour on a fake recogniser: geometry, ids, failures, ownership."""

from __future__ import annotations

import hashlib
import sys

import pytest
from ocrrag_core import ConfigError, OcrFailed, RawDoc, UnsupportedFormat
from ocrrag_plugin_ocr_paddle import Line, PaddleOcr, PaddleSettings
from paddle_fakes import (
    LINE_TEXT,
    FakeLayout,
    FakeRecognizer,
    FakeTableParser,
    pdf_bytes,
    png_bytes,
)


def _settings(**overrides: object) -> PaddleSettings:
    return PaddleSettings.model_validate({"dpi": 72, "max_side": 600} | overrides)


async def _engine(recognizer: FakeRecognizer, **overrides: object) -> PaddleOcr:
    engine = PaddleOcr(recognizer=recognizer)
    await engine.setup(_settings(**overrides), {})
    return engine


def _pdf(pages: int = 2) -> RawDoc:
    return RawDoc(uri="акт.pdf", data=pdf_bytes(pages), media_type="application/pdf")


async def test_pdf_becomes_pages_with_pixel_geometry() -> None:
    recognizer = FakeRecognizer()
    engine = await _engine(recognizer, max_side=2600)

    raw = _pdf()
    doc = await engine.to_document(raw)

    sha = hashlib.sha256(raw.data).hexdigest()
    assert doc.id == sha[:16]
    assert doc.content_hash == sha
    assert doc.source == "акт.pdf"
    assert {k: v for k, v in doc.attrs.items() if not k.startswith("ocr.confidence.")} == {
        "ocr": "paddle",
        "size": "tiny",
        "dpi": "72",
    }
    assert len(doc.pages) == 2
    assert len(recognizer.calls) == 2
    assert all(png.startswith(b"\x89PNG") for png in recognizer.calls)

    for page in doc.pages:
        assert (page.width, page.height) == (595, 842)
        assert page.blocks[0].text == LINE_TEXT
        bbox = page.blocks[0].bbox
        assert bbox is not None
        assert (bbox.x0, bbox.y0, bbox.x1, bbox.y1) == (10.0, 20.0, 100.0, 40.0)


async def test_block_ids_are_unique_and_stable() -> None:
    raw = _pdf()
    first = await (await _engine(FakeRecognizer())).to_document(raw)
    second = await (await _engine(FakeRecognizer())).to_document(raw)

    ids = [block.id for page in first.pages for block in page.blocks]
    assert len(ids) == len(set(ids))
    assert ids == [block.id for page in second.pages for block in page.blocks]
    assert ids[0] == f"{first.content_hash[:8]}-p0-b0"


async def test_boxes_are_clamped_into_the_page() -> None:
    recognizer = FakeRecognizer(
        reply=[
            Line(text="слева", bbox=(-20, -5, 100, 50)),
            Line(text="справа", bbox=(500, 800, 900, 1200)),
            Line(text="вверх ногами", bbox=(200, 300, 150, 250)),
        ]
    )
    doc = await (await _engine(recognizer, max_side=2600)).to_document(_pdf(1))

    blocks = doc.pages[0].blocks
    assert [(b.bbox.x0, b.bbox.y0, b.bbox.x1, b.bbox.y1) for b in blocks if b.bbox] == [
        (0.0, 0.0, 100.0, 50.0),
        (500.0, 800.0, 595.0, 842.0),
        (150.0, 250.0, 200.0, 300.0),
    ]


async def test_empty_lines_are_dropped_and_confidence_is_clamped() -> None:
    recognizer = FakeRecognizer(
        reply=[
            Line(text="   ", bbox=(0, 0, 10, 10)),
            Line(text="  живой текст ", bbox=(0, 0, 10, 10), confidence=1.7),
            Line(text="дрожит", bbox=(0, 0, 10, 10), confidence=-0.2),
        ]
    )
    doc = await (await _engine(recognizer)).to_document(_pdf(1))

    blocks = doc.pages[0].blocks
    assert [block.text for block in blocks] == ["живой текст", "дрожит"]
    assert [block.confidence for block in blocks] == [1.0, 0.0]
    assert blocks[0].type == "text"


async def test_image_keeps_its_own_size() -> None:
    doc = await (await _engine(FakeRecognizer())).to_document(
        RawDoc(uri="скан.png", data=png_bytes((300, 400)), media_type="image/png")
    )

    assert len(doc.pages) == 1
    assert (doc.pages[0].width, doc.pages[0].height) == (300, 400)


async def test_unsupported_media_type_is_permanent() -> None:
    engine = await _engine(FakeRecognizer())
    with pytest.raises(UnsupportedFormat):
        await engine.to_document(RawDoc(uri="a.zip", data=b"PK\x03\x04", media_type="app/zip"))


async def test_office_document_bypass() -> None:
    rec = FakeRecognizer()
    engine = await _engine(rec)
    raw = RawDoc(
        uri="test.csv",
        data=b"a,b\n1,2\n",
        media_type="text/csv",
    )
    doc = await engine.to_document(raw)
    assert not rec.calls, "recognizer should not be called for office/text document"
    assert len(doc.pages) == 1


async def test_recognizer_failure_is_not_swallowed() -> None:
    engine = await _engine(FakeRecognizer(error=OcrFailed("paddle inference failed: boom")))
    with pytest.raises(OcrFailed, match="boom"):
        await engine.to_document(_pdf(1))


async def test_injected_recognizer_is_not_closed() -> None:
    recognizer = FakeRecognizer()
    engine = await _engine(recognizer)

    await engine.aclose()

    assert recognizer.closed is False


async def test_built_recognizer_is_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = FakeRecognizer()
    layout = FakeLayout()
    tables = FakeTableParser()
    monkeypatch.setattr("ocrrag_plugin_ocr_paddle.backend.build_recognizer", lambda settings: built)
    monkeypatch.setattr("ocrrag_plugin_ocr_paddle.backend.build_layout", lambda settings: layout)
    monkeypatch.setattr(
        "ocrrag_plugin_ocr_paddle.backend.build_table_parser", lambda settings: tables
    )
    engine = PaddleOcr()
    await engine.setup(_settings(), {})

    await engine.aclose()

    assert built.closed is True
    assert layout.closed is True
    assert tables.closed is True


async def test_setup_without_paddle_says_which_extra_to_install(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ocrrag_plugin_ocr_paddle.backend import build_recognizer

    monkeypatch.setitem(sys.modules, "paddleocr", None)

    with pytest.raises(ConfigError, match="--extra paddle"):
        build_recognizer(_settings())


async def test_missing_layout_model_degrades_to_line_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = FakeRecognizer()

    def no_layout(settings: PaddleSettings) -> FakeLayout:
        raise ConfigError("cannot build the layout model")

    monkeypatch.setattr("ocrrag_plugin_ocr_paddle.backend.build_recognizer", lambda settings: built)
    monkeypatch.setattr("ocrrag_plugin_ocr_paddle.backend.build_layout", no_layout)
    engine = PaddleOcr()
    await engine.setup(_settings(), {})

    doc = await engine.to_document(_pdf(1))

    assert doc.pages[0].ordered is False
    assert "layout" not in doc.attrs
    await engine.aclose()
    assert built.closed is True


async def test_missing_table_model_keeps_layout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    layout = FakeLayout()

    def no_tables(settings: PaddleSettings) -> FakeTableParser:
        raise ConfigError("cannot build the table pipeline")

    monkeypatch.setattr(
        "ocrrag_plugin_ocr_paddle.backend.build_recognizer", lambda s: FakeRecognizer()
    )
    monkeypatch.setattr("ocrrag_plugin_ocr_paddle.backend.build_layout", lambda s: layout)
    monkeypatch.setattr("ocrrag_plugin_ocr_paddle.backend.build_table_parser", no_tables)
    engine = PaddleOcr()
    await engine.setup(_settings(), {})

    doc = await engine.to_document(_pdf(1))

    assert doc.pages[0].ordered is True
    assert "tables" not in doc.attrs
    await engine.aclose()
    assert layout.closed is True


async def test_to_document_before_setup_is_a_config_error() -> None:
    engine = PaddleOcr(recognizer=FakeRecognizer())
    with pytest.raises(ConfigError, match="setup"):
        await engine.to_document(_pdf(1))
