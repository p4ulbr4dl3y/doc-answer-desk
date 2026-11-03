"""OCR conformance: geometry, ids, determinism, failure modes."""

from __future__ import annotations

from collections.abc import Sequence

from ..ports import OcrEngine
from ..types import RawDoc
from .plugin import check_plugin_identity

_TOLERANCE = 1.0


async def check_ocr(
    engine: OcrEngine,
    samples: Sequence[RawDoc],
    *,
    deterministic: bool = True,
) -> None:
    check_plugin_identity("ocr", engine)
    assert samples, "need at least one RawDoc sample"

    for raw in samples:
        doc = await engine.to_document(raw)
        assert doc.pages, f"no pages for {raw.uri}"
        assert doc.source == raw.uri, f"document.source {doc.source!r} != raw.uri {raw.uri!r}"

        block_ids = [b.id for page in doc.pages for b in page.blocks]
        assert len(block_ids) == len(set(block_ids)), f"duplicate block ids for {raw.uri}"
        assert all(block_ids), "empty block id"

        for page in doc.pages:
            for block in page.blocks:
                if engine.capabilities.tables and "<table" in block.text.lower():
                    assert block.tables, (
                        f"table markup leaked past {block.id}: parse it into Block.tables"
                    )
                if block.bbox is None:
                    continue
                assert page.width, "page width required when bbox is reported"
                assert page.height, "page height required when bbox is reported"
                bbox = block.bbox
                assert bbox.x1 >= bbox.x0, f"inverted bbox x in {block.id}"
                assert bbox.y1 >= bbox.y0, f"inverted bbox y in {block.id}"
                assert bbox.x0 >= -_TOLERANCE, f"bbox x0 negative in {block.id}"
                assert bbox.x1 <= page.width + _TOLERANCE, f"bbox out of page width in {block.id}"
                assert bbox.y0 >= -_TOLERANCE, f"bbox y0 negative in {block.id}"
                assert bbox.y1 <= page.height + _TOLERANCE, f"bbox out of page height in {block.id}"

        if deterministic:
            again = await engine.to_document(raw)
            assert again.text == doc.text, "OCR must be deterministic for the same input"
