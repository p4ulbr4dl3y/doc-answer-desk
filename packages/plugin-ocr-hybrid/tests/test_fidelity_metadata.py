"""Routing and deterministic IDs must not strip the delegated engine's metadata."""

from fakes import FakeEngine, make_png
from ocrrag_core import Block, Document, Page, RawDoc
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_hybrid import HybridOcr, HybridSettings
from ocrrag_plugin_ocr_hybrid.router import has_healthy_word_spacing


def test_garbled_unicode_layer_is_not_treated_as_digital_text() -> None:
    assert not has_healthy_word_spacing("\ue001\ue002\ue003\ue004 foo bar " * 12)
    assert not has_healthy_word_spacing("\ufffd\ufffd\ufffd foo bar " * 12)
    assert has_healthy_word_spacing("A valid PDF text layer with enough ordinary text and spacing.")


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
