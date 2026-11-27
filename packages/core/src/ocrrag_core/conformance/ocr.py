"""OCR conformance: geometry, ids, determinism, layout, tables, failure modes."""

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
    table_blocks = 0
    layout_signal = False

    for raw in samples:
        doc = await engine.to_document(raw)
        assert doc.pages, f"no pages for {raw.uri}"
        assert doc.source == raw.uri, f"document.source {doc.source!r} != raw.uri {raw.uri!r}"

        block_ids = [b.id for page in doc.pages for b in page.blocks]
        assert len(block_ids) == len(set(block_ids)), f"duplicate block ids for {raw.uri}"
        assert all(block_ids), "empty block id"

        for page in doc.pages:
            if page.ordered or any(block.type != "text" for block in page.blocks):
                layout_signal = True
            for block in page.blocks:
                if block.tables:
                    table_blocks += 1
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
            assert again == doc, (
                "OCR must be deterministic for the same input: block ids, bbox, tables, "
                "types and attrs must match, not only the joined text"
            )

    if engine.capabilities.layout:
        # `layout=True` is what lets a chunker keep `Page.ordered` and the block types it
        # reads (ADR-0059). An engine that declares it and returns only flat text has
        # nothing for the chunker to respect, so at least one sample must carry structure.
        assert layout_signal, (
            "engine declares capabilities.layout=True, but no page is ordered and no block "
            "has a non-text type: add a structured sample or drop the claim"
        )
    if engine.capabilities.tables:
        # A `text/plain` sample is text, but it can still carry `<table>` markup: the fake
        # engine parses exactly that. The claim is only provable when some sample yields a
        # structured table, whatever its media type.
        assert table_blocks, (
            "engine declares capabilities.tables=True, but no sample produced a non-empty "
            "Block.tables: add a table sample to the conformance suite"
        )
