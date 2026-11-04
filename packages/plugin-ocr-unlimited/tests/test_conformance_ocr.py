"""Conformance of the `ocr@2` port, on a fake client so no GPU is needed."""

from __future__ import annotations

from ocr_unlimited_fakes import FakeClient, pdf_bytes, png_bytes
from ocrrag_core import RawDoc
from ocrrag_core.conformance import check_ocr
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_unlimited import UnlimitedOcr, UnlimitedSettings

TABLE_PAGE = (
    "<PAGE><BLOCK>text[10, 20, 900, 300]<FORK>строка"
    "<BLOCK>table[10, 320, 900, 600]<FORK>"
    "<table><tr><th>Наименование</th><th>Количество</th></tr>"
    "<tr><td>Яблоки</td><td>1</td></tr></table>"
)


def _samples() -> list[RawDoc]:
    return [
        RawDoc(uri="акт.pdf", data=pdf_bytes(1), media_type="application/pdf"),
        RawDoc(uri="скан.png", data=png_bytes(), media_type="image/png"),
    ]


async def test_conformance_ocr() -> None:
    # `capabilities.tables=True` obliges the engine to attach structured tables, so the
    # fake model replies with a table block, not only prose.
    engine = UnlimitedOcr(client=FakeClient(reply=TABLE_PAGE))
    await engine.setup(UnlimitedSettings(dpi=72, max_side=600), PluginDeps())

    await check_ocr(engine, _samples())

    await engine.aclose()
