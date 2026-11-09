"""Engine behaviour on a fake client: geometry, ids, windows and failure modes."""

from __future__ import annotations

import hashlib

import pytest
from ocr_unlimited_fakes import BLOCK_TEXT, FakeClient, pdf_bytes, png_bytes
from ocrrag_core import ConfigError, OcrFailed, RawDoc, UnsupportedFormat
from ocrrag_plugin_ocr_unlimited import UnlimitedOcr, UnlimitedSettings
from pydantic import BaseModel


def _settings(**overrides: object) -> UnlimitedSettings:
    base = {"dpi": 72, "max_side": 600, "timeout_s": 30.0}
    return UnlimitedSettings.model_validate(base | overrides)


async def _engine(client: FakeClient, **overrides: object) -> UnlimitedOcr:
    engine = UnlimitedOcr(client=client)
    await engine.setup(_settings(**overrides), {})
    return engine


def _pdf(pages: int = 2) -> RawDoc:
    return RawDoc(uri="акт.pdf", data=pdf_bytes(pages), media_type="application/pdf")


async def test_pdf_becomes_pages_with_pixel_geometry() -> None:
    client = FakeClient()
    engine = await _engine(client, pages_per_request=2)

    raw = _pdf()
    doc = await engine.to_document(raw)

    sha = hashlib.sha256(raw.data).hexdigest()
    assert doc.id == sha[:16]
    assert doc.content_hash == sha
    assert doc.source == "акт.pdf"
    assert doc.attrs == {"ocr": "unlimited", "mode": "base", "dpi": "72"}
    assert len(doc.pages) == 2
    assert len(client.calls) == 1
    assert len(client.calls[0].images) == 2
    assert all(image.startswith(b"\x89PNG") for image in client.calls[0].images)

    for page in doc.pages:
        assert page.width > 0
        assert page.height > 0
        assert page.blocks[0].text == BLOCK_TEXT.format(n=page.index)
        bbox = page.blocks[0].bbox
        assert bbox is not None
        assert 0.0 <= bbox.x0 <= bbox.x1 <= page.width
        assert 0.0 <= bbox.y0 <= bbox.y1 <= page.height
        # 10/1000 and 900/1000 of the page width, in pixels.
        assert bbox.x0 == pytest.approx(page.width * 0.01, abs=0.01)
        assert bbox.x1 == pytest.approx(page.width * 0.9, abs=0.01)


async def test_block_ids_are_unique_and_stable() -> None:
    raw = _pdf()
    first = await (await _engine(FakeClient())).to_document(raw)
    second = await (await _engine(FakeClient())).to_document(raw)

    ids = [block.id for page in first.pages for block in page.blocks]
    assert len(ids) == len(set(ids))
    assert ids == [block.id for page in second.pages for block in page.blocks]
    assert first.text == second.text
    assert ids[0] == f"{first.content_hash[:8]}-p0-b0"


async def test_pages_per_request_one_makes_two_calls() -> None:
    client = FakeClient()
    engine = await _engine(client, pages_per_request=1)

    doc = await engine.to_document(_pdf(2))

    assert len(doc.pages) == 2
    assert [len(call.images) for call in client.calls] == [1, 1]
    assert [call.max_tokens for call in client.calls] == [8192, 8192]


async def test_max_tokens_scales_with_the_window() -> None:
    client = FakeClient()
    engine = await _engine(client, pages_per_request=2, max_tokens_per_page=1000)

    await engine.to_document(_pdf(3))

    assert [len(call.images) for call in client.calls] == [2, 1]
    assert [call.max_tokens for call in client.calls] == [2000, 1000]


async def test_gundam_mode_is_forwarded() -> None:
    client = FakeClient()
    engine = await _engine(client, mode="gundam")

    await engine.to_document(_pdf(1))

    assert client.calls[0].gundam is True


async def test_png_image_becomes_one_page() -> None:
    client = FakeClient()
    engine = await _engine(client)
    raw = RawDoc(uri="scan.png", data=png_bytes(), media_type="image/png")

    doc = await engine.to_document(raw)

    assert len(doc.pages) == 1
    assert doc.pages[0].width <= 600
    assert doc.pages[0].height <= 600


async def test_truncated_answer_is_an_ocr_failure() -> None:
    engine = await _engine(FakeClient(finish_reason="length"))

    with pytest.raises(OcrFailed, match="finish_reason=length"):
        await engine.to_document(_pdf(1))


async def test_unparsable_answer_is_an_ocr_failure() -> None:
    engine = await _engine(FakeClient(reply="модель забыла про маркеры"))

    with pytest.raises(OcrFailed, match="unparsable"):
        await engine.to_document(_pdf(1))


async def test_v1_det_weights_are_named_instead_of_looking_like_a_blank_page() -> None:
    client = FakeClient(reply="<|det|>text [10, 20, 900, 300]<|/det|>страница 1")
    engine = await _engine(client, pages_per_request=1)

    with pytest.raises(OcrFailed, match="Unlimited-OCR v1"):
        await engine.to_document(_pdf(1))


async def test_v1_page_marker_dialect_is_named_too() -> None:
    """The checkpoint on this box writes `<PAGE>type [box]text`, no `<BLOCK>` at all."""
    client = FakeClient(reply="<PAGE>header [34, 75, 157, 93]Форма по КНД 1114307")
    engine = await _engine(client, pages_per_request=1)

    with pytest.raises(OcrFailed, match="Unlimited-OCR v1"):
        await engine.to_document(_pdf(1))


async def test_a_recoverable_page_is_kept_and_the_repair_is_counted() -> None:
    """One extra `<FORK>` used to cost the whole page; now it is a line break plus a counter."""
    client = FakeClient(reply="<BLOCK>text[10, 20, 900, 300]<FORK>первая<FORK>вторая")
    engine = await _engine(client, pages_per_request=1)

    doc = await engine.to_document(_pdf(1))

    assert len(doc.pages) == 1
    assert doc.pages[0].blocks[0].text == "первая\nвторая"
    assert doc.attrs["extra_forks"] == "1"
    assert "dropped_blocks" not in doc.attrs


async def test_an_unknown_label_is_counted_but_the_block_is_kept() -> None:
    client = FakeClient(reply="<BLOCK>stamp[10, 20, 900, 300]<FORK>печать")
    engine = await _engine(client, pages_per_request=1)

    doc = await engine.to_document(_pdf(1))

    assert doc.pages[0].blocks[0].type == "other"
    assert doc.pages[0].blocks[0].text == "печать"
    assert doc.attrs["unknown_labels"] == "1"


async def test_strict_parse_turns_the_same_page_into_a_failure() -> None:
    client = FakeClient(reply="<BLOCK>text[10, 20, 900, 300]<FORK>первая<FORK>вторая")
    engine = await _engine(client, pages_per_request=1, strict_parse=True)

    with pytest.raises(OcrFailed, match="unparsable"):
        await engine.to_document(_pdf(1))


async def test_page_count_mismatch_is_an_ocr_failure() -> None:
    engine = await _engine(
        FakeClient(reply="<PAGE><BLOCK>text[0,0,10,10]<FORK>a"), pages_per_request=2
    )

    with pytest.raises(OcrFailed, match="returned 1 page"):
        await engine.to_document(_pdf(2))


async def test_unsupported_media_type() -> None:
    engine = await _engine(FakeClient())
    raw = RawDoc(uri="archive.zip", data=b"PK\x03\x04", media_type="application/zip")

    with pytest.raises(UnsupportedFormat):
        await engine.to_document(raw)


async def test_office_document_bypass() -> None:
    client = FakeClient()
    engine = await _engine(client)
    raw = RawDoc(
        uri="doc.docx",
        data=b"not docx zip",
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    with pytest.raises(UnsupportedFormat):
        # Dispatched to extract_office_document; raises UnsupportedFormat on invalid zip
        await engine.to_document(raw)
    assert not client.calls, "client should not be invoked for office document"


async def test_setup_is_required() -> None:
    engine = UnlimitedOcr(client=FakeClient())

    with pytest.raises(ConfigError):
        await engine.to_document(_pdf(1))


async def test_invalid_settings_become_config_errors() -> None:
    class Foreign(BaseModel):
        dpi: int = 10

    engine = UnlimitedOcr(client=FakeClient())

    with pytest.raises(ConfigError, match="settings are invalid"):
        await engine.setup(Foreign(), {})


async def test_injected_client_is_not_closed() -> None:
    client = FakeClient()
    engine = await _engine(client)

    await engine.aclose()

    assert client.closed is False


async def test_own_client_is_closed(monkeypatch) -> None:
    created: list[FakeClient] = []

    def factory(*args: object, **kwargs: object) -> FakeClient:
        client = FakeClient()
        created.append(client)
        return client

    monkeypatch.setattr("ocrrag_plugin_ocr_unlimited.engine.LlamaServerClient", factory)
    engine = UnlimitedOcr()
    await engine.setup(_settings(), {})

    await engine.aclose()
    await engine.aclose()

    assert [client.closed for client in created] == [True]


async def test_single_page_without_page_marker_is_accepted() -> None:
    """Observed live: llama.cpp returns page one starting straight at <BLOCK>."""
    client = FakeClient(reply="<BLOCK>text[10, 20, 900, 300]<FORK>страница без маркера")
    engine = await _engine(client, pages_per_request=1)

    doc = await engine.to_document(_pdf(1))

    assert len(doc.pages) == 1
    assert doc.pages[0].blocks[0].text == "страница без маркера"


async def test_multi_page_window_without_markers_fails_loudly() -> None:
    """Without <PAGE> the page boundary is unknown: guessing would shift every page."""
    client = FakeClient(reply="<BLOCK>text[10, 20, 900, 300]<FORK>одна страница")
    engine = await _engine(client, pages_per_request=2)

    with pytest.raises(OcrFailed, match="unparsable"):
        await engine.to_document(_pdf(2))
