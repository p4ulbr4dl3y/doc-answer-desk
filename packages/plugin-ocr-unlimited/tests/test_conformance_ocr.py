"""Conformance of the `ocr@1` port, on a fake client so no GPU is needed."""

from __future__ import annotations

from ocr_unlimited_fakes import FakeClient, pdf_bytes, png_bytes
from ocrrag_core import RawDoc
from ocrrag_core.conformance import check_ocr
from ocrrag_plugin_ocr_unlimited import UnlimitedOcr, UnlimitedSettings


def _samples() -> list[RawDoc]:
    return [
        RawDoc(uri="акт.pdf", data=pdf_bytes(2), media_type="application/pdf"),
        RawDoc(uri="скан.png", data=png_bytes(), media_type="image/png"),
    ]


async def test_conformance_ocr() -> None:
    engine = UnlimitedOcr(client=FakeClient())
    await engine.setup(UnlimitedSettings(dpi=72, max_side=600), {})

    await check_ocr(engine, _samples())

    await engine.aclose()
