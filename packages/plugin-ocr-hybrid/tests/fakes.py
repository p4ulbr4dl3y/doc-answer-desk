"""Test fakes for hybrid OCR tests."""

from __future__ import annotations

import io
from typing import Any

from ocrrag_core import (
    BBox,
    Block,
    Capabilities,
    Document,
    Page,
    RawDoc,
    Spec,
    TableCell,
    TableData,
    TableRow,
)
from ocrrag_core.ports import PluginDeps
from PIL import Image


class FakeEngineSettings(Spec):
    extra_field: str = ""


class FakeEngine:
    name = "fake"
    protocol_version = "ocr@2"
    settings_model = FakeEngineSettings
    capabilities = Capabilities(
        languages=("ru", "en"),
        bbox=True,
        tables=True,
        layout=True,
        needs_gpu=False,
        max_batch=1,
    )

    def __init__(self, reply: Document | None = None) -> None:
        self.reply = reply
        self.calls: list[RawDoc] = []
        self.setup_called = False
        self.closed = False

    async def setup(self, config: Any, deps: PluginDeps) -> None:
        self.setup_called = True

    async def to_document(self, raw: RawDoc) -> Document:
        self.calls.append(raw)
        if self.reply is not None:
            pages = tuple(
                Page(
                    index=p.index,
                    width=p.width or 600,
                    height=p.height or 800,
                    blocks=p.blocks,
                    ordered=p.ordered,
                )
                for p in self.reply.pages
            )
            return Document(
                id=self.reply.id,
                source=raw.uri,
                content_hash=self.reply.content_hash or "fakehash",
                pages=pages,
            )
        b = Block(
            id="b0",
            type="text",
            text="Распознанный текст на скане",
            bbox=BBox(x0=10.0, y0=10.0, x1=200.0, y1=50.0),
        )
        p = Page(index=0, width=600, height=800, blocks=(b,), ordered=True)
        return Document(id="doc0", source=raw.uri, content_hash="fakehash", pages=(p,))

    async def aclose(self) -> None:
        self.closed = True


def make_digital_pdf(
    text: str = "This is a digital PDF document with healthy word spacing for testing.",
    size: tuple[int, int] = (612, 792),
) -> bytes:
    w, h = size
    stream_data = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode("latin1")
    stream_len = len(stream_data)

    header = (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
    )
    page_obj = (
        f"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 {w} {h}] "
        f"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
    ).encode("latin1")
    font_obj = b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n"
    stream_obj = (
        f"5 0 obj << /Length {stream_len} >> stream\n".encode("latin1")
        + stream_data
        + b"\nendstream\nendobj\n"
    )
    trailer = (
        b"xref\n0 6\n0000000000 65535 f \ntrailer << /Size 6 /Root 1 0 R >>\nstartxref\n50\n%%EOF\n"
    )
    return header + page_obj + font_obj + stream_obj + trailer


def make_mixed_pdf() -> bytes:
    w, h = 612, 792
    text = "Digital first page with healthy word spacing and plenty of characters."
    stream_data = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode("latin1")
    stream_len = len(stream_data)

    header = (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R 6 0 R] /Count 2 >> endobj\n"
    )
    p1_obj = (
        f"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 {w} {h}] "
        f"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
    ).encode("latin1")
    font_obj = b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n"
    s1_obj = (
        f"5 0 obj << /Length {stream_len} >> stream\n".encode("latin1")
        + stream_data
        + b"\nendstream\nendobj\n"
    )
    p2_obj = (
        f"6 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 {w} {h}] "
        f"/Resources << >> /Contents 7 0 R >> endobj\n"
    ).encode("latin1")
    s2_obj = b"7 0 obj << /Length 0 >> stream\n\nendstream\nendobj\n"
    trailer = (
        b"xref\n0 8\n0000000000 65535 f \ntrailer << /Size 8 /Root 1 0 R >>\nstartxref\n50\n%%EOF\n"
    )
    return header + p1_obj + font_obj + s1_obj + p2_obj + s2_obj + trailer


def make_raster_pdf(pages: int = 1, size: tuple[int, int] = (595, 842)) -> bytes:
    images = [Image.new("RGB", size, "white") for _ in range(pages)]
    buffer = io.BytesIO()
    images[0].save(
        buffer,
        format="PDF",
        save_all=True,
        append_images=images[1:],
        resolution=72,
    )
    return buffer.getvalue()


def make_png(size: tuple[int, int] = (300, 400)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "white").save(buffer, format="PNG")
    return buffer.getvalue()


def make_table_doc(uri: str = "таблица.png") -> Document:
    cell1 = TableCell(text="Заголовок 1", header=True)
    cell2 = TableCell(text="Заголовок 2", header=True)
    cell3 = TableCell(text="Данные 1")
    cell4 = TableCell(text="Данные 2")
    row1 = TableRow(cells=(cell1, cell2))
    row2 = TableRow(cells=(cell3, cell4))
    table = TableData(rows=(row1, row2))

    b_text = Block(
        id="b_text",
        type="text",
        text="Текст перед таблицей",
        bbox=BBox(x0=20.0, y0=20.0, x1=200.0, y1=40.0),
    )
    table_html = (
        "<table><tr><th>Заголовок 1</th><th>Заголовок 2</th></tr>"
        "<tr><td>Данные 1</td><td>Данные 2</td></tr></table>"
    )
    b_table = Block(
        id="b_table",
        type="table",
        text=table_html,
        bbox=BBox(x0=20.0, y0=50.0, x1=500.0, y1=300.0),
        tables=(table,),
    )
    page = Page(index=0, width=600, height=800, blocks=(b_text, b_table), ordered=True)
    return Document(id="doc_table", source=uri, content_hash="tablehash", pages=(page,))
