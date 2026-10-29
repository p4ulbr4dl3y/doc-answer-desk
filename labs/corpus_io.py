"""Recorded OCR corpus -> core IR. Shared by the grid and the worst-chunk review.

The corpus is `runs/uocr2-q4km-ru-20261028/ru-q4km/pages/*.jsonl`: one JSON object per
page with the model's raw marker stream. Parsing goes through the production parser, so
any number measured on the corpus includes the same page rejections the pipeline sees.
"""

from __future__ import annotations

import glob
import json
from pathlib import Path

from ocrrag_core.types import BBox, Block, Document, Page
from ocrrag_plugin_ocr_unlimited import parser
from ocrrag_plugin_ocr_unlimited.parser import ParseError, parse_pages


def page(parsed: parser.ParsedPage) -> Page:
    blocks = [
        Block(
            id=f"p{parsed.index}-b{position}",
            type=item.type,
            text=item.text,
            bbox=None
            if item.bbox is None
            else BBox(x0=item.bbox[0], y0=item.bbox[1], x1=item.bbox[2], y1=item.bbox[3]),
        )
        for position, item in enumerate(parsed.blocks)
    ]
    # Page size is not in the corpus records at this level; geometry-dependent settings
    # only need a frame, and `Document` treats a zero page as unknown.
    return Page(index=parsed.index, width=0, height=0, blocks=tuple(blocks))


def read_corpus(corpus: Path, limit: int | None = None) -> tuple[list[Document], int]:
    """Documents in file order and the number of pages the production parser refused."""
    documents: list[Document] = []
    broken = 0
    for path in sorted(glob.glob(str(corpus / "*.jsonl")))[:limit]:
        rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]
        pages: list[Page] = []
        for record in rows:
            try:
                parsed = parse_pages(record["raw"], first_index=record["page"] - 1)
            except ParseError:
                broken += 1
                continue
            pages.extend(page(item) for item in parsed)
        if not pages:
            continue
        documents.append(
            Document(
                id=str(rows[0].get("doc_sha256", rows[0]["doc"]))[:16],
                source=rows[0]["doc"],
                content_hash=str(rows[0].get("doc_sha256", "0")),
                pages=tuple(pages),
            )
        )
    return documents, broken
