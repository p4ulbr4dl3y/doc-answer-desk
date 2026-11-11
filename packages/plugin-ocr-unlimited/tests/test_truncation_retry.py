"""Tests for UnlimitedOcr truncation retry and preprocess provenance attrs."""

from __future__ import annotations

from ocr_unlimited_fakes import Call, pdf_bytes
from ocrrag_core import RawDoc
from ocrrag_plugin_ocr_unlimited import UnlimitedOcr, UnlimitedSettings
from ocrrag_plugin_ocr_unlimited.client import ParseResult


class _TruncateOnceClient:
    def __init__(self) -> None:
        self.calls: list[Call] = []

    async def parse(
        self,
        page_pngs: list[bytes],
        *,
        gundam: bool,
        max_tokens: int,
        no_repeat_ngram_size: int = 0,
        no_repeat_ngram_window: int = 0,
    ) -> ParseResult:
        self.calls.append(
            Call(
                images=list(page_pngs),
                gundam=gundam,
                max_tokens=max_tokens,
                no_repeat_ngram_size=no_repeat_ngram_size,
                no_repeat_ngram_window=no_repeat_ngram_window,
            )
        )
        if len(self.calls) == 1:
            return ParseResult(
                text="<PAGE><BLOCK>text[10,10,200,40]<FORK>обрыв", finish_reason="length"
            )
        return ParseResult(
            text="<PAGE><BLOCK>text[10,10,200,40]<FORK>полный текст страницы",
            finish_reason="stop",
        )

    async def aclose(self) -> None:
        return None


async def test_truncated_window_retries_with_doubled_token_budget() -> None:
    client = _TruncateOnceClient()
    engine = UnlimitedOcr(client=client)
    await engine.setup(
        UnlimitedSettings(dpi=72, max_side=600, max_tokens_per_page=1024, truncation_retries=1),
        {},
    )
    try:
        doc = await engine.to_document(
            RawDoc(uri="dense.pdf", data=pdf_bytes(1), media_type="application/pdf")
        )
    finally:
        await engine.aclose()

    assert len(client.calls) == 2
    assert client.calls[0].max_tokens == 1024
    assert client.calls[1].max_tokens == 2048
    assert doc.attrs.get("retried_truncated_pages") == "1"
    assert doc.pages[0].blocks[0].text == "полный текст страницы"
