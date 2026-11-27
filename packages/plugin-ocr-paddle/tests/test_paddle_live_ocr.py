"""Live check against real PP-OCRv6 weights. Integration only: needs the `paddle` extra."""

from __future__ import annotations

import os
import time
from pathlib import Path

import anyio
import pytest
from ocrrag_core import RawDoc
from ocrrag_plugin_ocr_paddle import PaddleOcr, PaddleSettings

IMAGE = Path(os.environ.get("OCR_PADDLE_IMAGE", ""))

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("OCR_PADDLE_IMAGE"), reason="OCR_PADDLE_IMAGE is unset"),
    pytest.mark.skipif(not IMAGE.exists(), reason=f"image is absent: {IMAGE}"),
]


async def test_live_page() -> None:
    pytest.importorskip("paddleocr")
    engine = PaddleOcr()
    await engine.setup(PaddleSettings(size="tiny"), {})

    started = time.perf_counter()
    data = await anyio.to_thread.run_sync(IMAGE.read_bytes)
    try:
        doc = await engine.to_document(RawDoc(uri=IMAGE.name, data=data, media_type="image/png"))
    finally:
        await engine.aclose()
    elapsed = time.perf_counter() - started

    blocks = doc.pages[0].blocks
    print(f"\nlive: {len(blocks)} lines in {elapsed:.1f}s")
    for block in blocks[:3]:
        print(f"  {block.text[:60]!r} {block.bbox} {block.confidence:.3f}")

    assert len(doc.pages) == 1
    assert blocks, "no text lines detected"
    ids = [block.id for block in blocks]
    assert len(ids) == len(set(ids))
    for block in blocks:
        assert block.bbox is not None
        assert 0.0 <= block.bbox.x0 <= block.bbox.x1 <= doc.pages[0].width
        assert 0.0 <= block.bbox.y0 <= block.bbox.y1 <= doc.pages[0].height
