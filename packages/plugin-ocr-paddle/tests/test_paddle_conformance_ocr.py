"""Conformance of the `ocr@1` port, on a fake recogniser so paddle is not needed."""

from __future__ import annotations

from ocrrag_core import RawDoc
from ocrrag_core.conformance import check_ocr
from ocrrag_plugin_ocr_paddle import PaddleOcr, PaddleSettings
from paddle_fakes import FakeRecognizer, pdf_bytes, png_bytes


def _samples() -> list[RawDoc]:
    return [
        RawDoc(uri="акт.pdf", data=pdf_bytes(2), media_type="application/pdf"),
        RawDoc(uri="скан.png", data=png_bytes(), media_type="image/png"),
    ]


async def test_conformance_ocr() -> None:
    engine = PaddleOcr(recognizer=FakeRecognizer())
    await engine.setup(PaddleSettings(dpi=72, max_side=600), {})

    await check_ocr(engine, _samples())

    await engine.aclose()
