"""Routing and deterministic IDs must not strip the delegated engine's metadata."""

from fakes import FakeEngine, make_png
from ocrrag_core import Block, Document, Page, RawDoc
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_hybrid import HybridOcr, HybridSettings
from ocrrag_plugin_ocr_hybrid.router import has_healthy_word_spacing


def test_garbled_unicode_layer_is_not_treated_as_digital_text() -> None:
    settings = HybridSettings()
    assert not has_healthy_word_spacing("\ue001\ue002\ue003\ue004 foo bar " * 12, settings)
    assert not has_healthy_word_spacing("\ufffd\ufffd\ufffd foo bar " * 12, settings)
    assert has_healthy_word_spacing(
        "A valid PDF text layer with enough ordinary text and spacing.", settings
    )


def _annotated_digital_pdf() -> bytes:
    text = "Digital document with healthy word spacing and enough characters here."
    stream_data = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode("latin1")
    page_obj = (
        "3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R /Annots [6 0 R] >> endobj\n"
    ).encode("latin1")
    return (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        + page_obj
        + b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n"
        + f"5 0 obj << /Length {len(stream_data)} >> stream\n".encode("latin1")
        + stream_data
        + b"\nendstream\nendobj\n"
        + b"6 0 obj << /Type /Annot /Subtype /Text /Rect [10 10 60 60] /Contents (note) >> endobj\n"
        + b"xref\n0 7\n0000000000 65535 f \n"
        + b"trailer << /Size 7 /Root 1 0 R >>\nstartxref\n50\n%%EOF\n"
    )


async def test_digital_pdf_annotations_surface_as_dropped_annotations() -> None:
    engine = HybridOcr(fast_engine=FakeEngine(), vlm_engine=FakeEngine())
    await engine.setup(HybridSettings(), PluginDeps())
    try:
        doc = await engine.to_document(
            RawDoc(uri="notes.pdf", data=_annotated_digital_pdf(), media_type="application/pdf")
        )
    finally:
        await engine.aclose()
    assert doc.attrs.get("hybrid.page.0.route") == "digital"
    assert doc.attrs.get("dropped_annotations") == "1"


async def test_hybrid_preserves_delegated_metadata_and_deduplicates_ids() -> None:
    class MetadataEngine(FakeEngine):
        async def to_document(self, raw: RawDoc) -> Document:
            return Document(
                id="original",
                source=raw.uri,
                content_hash="hash",
                source_name="scan.png",
                media_type=raw.media_type,
                title="Correct title",
                title_source="ocr",
                heading="Heading",
                origin="upload",
                attrs={"ocr": "fast", "deskewed": "1"},
                pages=(
                    Page(
                        index=0,
                        width=100,
                        height=100,
                        blocks=(
                            Block(id="same", text="one"),
                            Block(id="same", text="two"),
                        ),
                    ),
                ),
            )

    fast, vlm = MetadataEngine(), FakeEngine()
    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(HybridSettings(), PluginDeps())
    try:
        doc = await engine.to_document(
            RawDoc(uri="scan.png", data=make_png(), media_type="image/png")
        )
    finally:
        await engine.aclose()
    assert doc.source_name == "scan.png"
    assert doc.heading == "Heading"
    assert doc.origin == "upload"
    assert doc.title == "Correct title"
    assert doc.attrs == {
        "ocr": "fast",
        "deskewed": "1",
        "hybrid.route": "fast",
        "hybrid.status": "accepted",
    }
    assert len({b.id for b in doc.pages[0].blocks}) == 2
