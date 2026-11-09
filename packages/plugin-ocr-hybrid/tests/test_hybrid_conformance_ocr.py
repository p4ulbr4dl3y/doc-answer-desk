"""Conformance test of the `ocr@2` port for `ocrrag-plugin-ocr-hybrid`."""

from __future__ import annotations

import pytest
from fakes import FakeEngine, make_digital_pdf, make_png, make_table_doc
from ocrrag_core import RawDoc
from ocrrag_core.conformance import check_ocr
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_hybrid import HybridOcr, HybridSettings


def _samples() -> list[RawDoc]:
    digital_text = (
        "This is a digital PDF document with healthy word spacing and plenty of text "
        "to satisfy the minimum character threshold for conformance testing."
    )
    return [
        RawDoc(
            uri="дигитал.pdf", data=make_digital_pdf(digital_text), media_type="application/pdf"
        ),
        RawDoc(uri="скан.png", data=make_png(), media_type="image/png"),
        RawDoc(uri="таблица.png", data=make_png(), media_type="image/png"),
    ]


@pytest.mark.asyncio
async def test_conformance_ocr():
    fast = FakeEngine(reply=make_table_doc("таблица.png"))
    vlm = FakeEngine(reply=make_table_doc("таблица.png"))
    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)

    await engine.setup(HybridSettings(), PluginDeps())
    await check_ocr(engine, _samples())
    await engine.aclose()
