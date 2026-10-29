"""Live check against the real patched `llama-server`. Integration only: no GPU, no test."""

from __future__ import annotations

import os
import time
from collections import Counter
from pathlib import Path

import pytest
from ocrrag_core import RawDoc
from ocrrag_plugin_ocr_unlimited import UnlimitedOcr, UnlimitedSettings

URL = os.environ.get("OCR_UNLIMITED_URL", "")
CORPUS_PDF = Path("/Users/yegor/work/corpus/pdf/ecology__mnr-gov-ru__1-26-63c1f480.pdf")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not URL, reason="OCR_UNLIMITED_URL is not set"),
    pytest.mark.skipif(not CORPUS_PDF.exists(), reason=f"corpus PDF is absent: {CORPUS_PDF}"),
]


@pytest.fixture(scope="module")
def pdf_data() -> bytes:
    return CORPUS_PDF.read_bytes()


async def test_live_document(pdf_data: bytes) -> None:
    """One page per request, the way a memory-tight deployment runs (`-np 1`)."""
    engine = UnlimitedOcr()
    await engine.setup(UnlimitedSettings(base_url=URL, pages_per_request=1), {})

    started = time.perf_counter()
    try:
        doc = await engine.to_document(
            RawDoc(uri=CORPUS_PDF.name, data=pdf_data, media_type="application/pdf")
        )
    finally:
        await engine.aclose()
    elapsed = time.perf_counter() - started

    kinds = Counter(block.type for page in doc.pages for block in page.blocks)
    print(
        f"\nlive: {len(doc.pages)} pages, {sum(kinds.values())} blocks, "
        f"{elapsed:.1f}s total, {elapsed / max(len(doc.pages), 1):.1f}s/page"
    )
    print(f"live: types {dict(kinds)}")
    for page in doc.pages:
        head = page.blocks[0].text.splitlines()[0][:40] if page.blocks else ""
        print(f"  p{page.index + 1}: {len(page.blocks)} blocks, first={head!r}")

    assert len(doc.pages) == 14
    assert all(page.blocks for page in doc.pages)
    ids = [block.id for page in doc.pages for block in page.blocks]
    assert len(ids) == len(set(ids))
    for page in doc.pages:
        for block in page.blocks:
            assert block.bbox is not None
            assert 0.0 <= block.bbox.x0 <= block.bbox.x1 <= page.width
            assert 0.0 <= block.bbox.y0 <= block.bbox.y1 <= page.height
    assert kinds["table"] > 0
    assert kinds["page_number"] + kinds["footer"] > 0
