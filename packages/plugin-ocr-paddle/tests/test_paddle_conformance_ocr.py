"""Conformance of the `ocr@2` port, on fakes so paddle is not needed."""

from __future__ import annotations

from ocrrag_core import RawDoc
from ocrrag_core.conformance import check_ocr
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_paddle import Line, PaddleOcr, PaddleSettings, Region
from paddle_fakes import (
    FakeLayout,
    FakeRecognizer,
    FakeTableParser,
    pdf_bytes,
    png_bytes,
)


def _samples() -> list[RawDoc]:
    return [
        RawDoc(uri="акт.pdf", data=pdf_bytes(2), media_type="application/pdf"),
        RawDoc(uri="скан.png", data=png_bytes(), media_type="image/png"),
        RawDoc(uri="таблица.png", data=png_bytes(), media_type="image/png"),
    ]


async def test_conformance_ocr() -> None:
    # `capabilities.tables=True` obliges the engine to emit structured tables, so the
    # suite needs a page whose layout model found a table region.
    engine = PaddleOcr(
        recognizer=FakeRecognizer(reply=[Line("ячейка", (10, 20, 100, 40))]),
        layout=FakeLayout(regions=[Region(kind="table", bbox=(0, 0, 300, 400))]),
        tables=FakeTableParser(),
    )
    await engine.setup(PaddleSettings(dpi=72, max_side=600), PluginDeps())

    await check_ocr(engine, _samples())

    await engine.aclose()
