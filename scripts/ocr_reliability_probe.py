"""Probe the two OCR reliability heuristics: text-layer trust and raster coverage ink.

Model-free and deterministic: it reads PDF text geometry and rasterizes, no OCR engine.
Run it before and after tuning the thresholds in `ocrrag_lib_pdf.completeness` and
`ocrrag_plugin_ocr_hybrid.router` to see what a change moves.

    uv run python scripts/ocr_reliability_probe.py data/bench/ocr_corpus
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ocrrag_core import Document, Page
from ocrrag_lib_pdf import extract_digital_pdf_pages, raster_coverage_reason, render_page
from ocrrag_plugin_ocr_hybrid.router import _text_chars, digital_page_defect
from ocrrag_plugin_ocr_hybrid.settings import HybridSettings


def _document(page: Page, uri: str) -> Document:
    return Document(id="probe", source=uri, content_hash="probe", pages=(page,))


def probe(path: Path) -> list[str]:
    data = path.read_bytes()
    pages, texts, _ = extract_digital_pdf_pages(data, "probe")
    lines = []
    for index, page in enumerate(pages):
        layer = _text_chars(texts[index])
        laid_out = sum(_text_chars(block.text) for block in page.blocks)
        tall = sum(
            1
            for block in page.blocks
            if block.bbox is not None and block.bbox.height > block.bbox.width * 1.5
        )
        defect = digital_page_defect(page, texts[index], HybridSettings.model_validate({})) or "-"
        png = render_page(
            data, media_type="application/pdf", index=index, dpi=200, max_side=2600
        ).png
        full = raster_coverage_reason(png, _document(page, str(path))) or "-"
        # Sensitivity control: keeping only the first block must be visible as a gap.
        first = page.model_copy(update={"blocks": tuple(page.blocks[:1])}) if page.blocks else page
        cut = raster_coverage_reason(png, _document(first, str(path))) or "-"
        lines.append(
            f"{path.stem:<22} p{index} layer={layer:<5} blocks={laid_out:<5} "
            f"tall={tall:<3} trust={defect:<16} coverage={full:<20} keep1={cut}"
        )
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path, help="directory of PDFs")
    args = parser.parse_args()
    total = 0
    for path in sorted(args.corpus.glob("*.pdf")):
        for line in probe(path):
            print(line)
            total += 1
    print(f"{total} pages probed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
