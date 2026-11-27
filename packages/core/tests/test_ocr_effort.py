"""`RawDoc.effort`: a thorough reading is asked of an engine that has one, or refused (ADR-0094)."""

import pytest
from helpers import DOC_URI, make_registry, make_spec
from ocrrag_core import Capabilities, ConfigError, Pipeline, RawDoc, SourceRef
from ocrrag_core.attrs import reread_page_attrs
from ocrrag_core.testing import FakeOcr


class ThoroughOcr(FakeOcr):
    """An engine with two readings: it records the effort and reports the route it took."""

    capabilities = FakeOcr.capabilities.model_copy(update={"thorough": True})

    def __init__(self) -> None:
        super().__init__()
        self.efforts: list[str] = []

    async def to_document(self, raw):
        self.efforts.append(raw.effort)
        doc = await super().to_document(raw)
        route = "vlm" if raw.effort == "thorough" else "fast"
        attrs = {"hybrid.route": route, "hybrid.status": "accepted"}
        if raw.effort == "thorough":
            attrs["hybrid.reasons"] = "requested"
        return doc.model_copy(update={"attrs": attrs})


async def _pipeline(ocr: type[FakeOcr]) -> Pipeline:
    return await Pipeline.build(make_spec(), make_registry(ocr={"fake": ocr}))


def test_the_capability_is_off_unless_an_engine_declares_it():
    assert Capabilities().thorough is False
    assert RawDoc(uri="a", data=b"", media_type="text/plain").effort == "auto"


async def test_a_pipeline_says_whether_its_ocr_has_a_thorough_reading():
    plain, thorough = await _pipeline(FakeOcr), await _pipeline(ThoroughOcr)
    try:
        assert plain.description().ocr_thorough is False
        assert thorough.description().ocr_thorough is True
    finally:
        await plain.aclose()
        await thorough.aclose()


async def test_an_engine_without_a_thorough_reading_refuses_instead_of_reading_as_usual():
    pipeline = await _pipeline(FakeOcr)
    try:
        old = await pipeline.ingest(SourceRef(uri=DOC_URI))
        with pytest.raises(ConfigError, match="thorough"):
            await pipeline.reread_page(old.id, 0, b"text", effort="thorough")
        with pytest.raises(ConfigError, match="thorough"):
            await pipeline.ingest_document(
                RawDoc(uri="a.txt", data=b"text", media_type="text/plain", effort="thorough")
            )
        assert await pipeline.document(old.id) == old
    finally:
        await pipeline.aclose()


async def test_a_thorough_page_reread_reaches_the_engine_and_rewrites_that_page_s_provenance():
    pipeline = await _pipeline(ThoroughOcr)
    try:
        old = await pipeline.ingest(SourceRef(uri=DOC_URI))
        assert old.attrs["hybrid.route"] == "fast"

        await pipeline.reread_page(old.id, 0, b"new reading of the page", effort="thorough")

        stored = await pipeline.document(old.id)
        assert stored is not None
        assert pipeline.part("ocr").efforts[-1] == "thorough"
        prefix = "hybrid.page.0." if len(stored.pages) > 1 else "hybrid."
        assert stored.attrs[prefix + "route"] == "vlm"
        assert stored.attrs[prefix + "reasons"] == "requested"
    finally:
        await pipeline.aclose()


def test_one_page_s_provenance_is_replaced_and_the_others_are_kept():
    previous = {
        "ocr": "hybrid",
        "hybrid.status": "accepted",
        "hybrid.page.0.route": "digital",
        "hybrid.page.0.status": "accepted",
        "hybrid.page.1.route": "fast",
        "hybrid.page.1.status": "accepted",
        "hybrid.page.1.preprocess.validation": "ok",
        "ocr.confidence.page.1.p10": "0.4",
        "department": "finance",
    }
    reading = {
        "hybrid.route": "vlm",
        "hybrid.status": "accepted",
        "hybrid.reasons": "requested",
        "ocr.confidence.page.0.p10": "0.9",
    }

    attrs = reread_page_attrs(previous, reading, 1, 2)

    assert attrs["hybrid.page.1.route"] == "vlm"
    assert attrs["hybrid.page.1.reasons"] == "requested"
    assert attrs["ocr.confidence.page.1.p10"] == "0.9"
    assert "hybrid.page.1.preprocess.validation" not in attrs, "the old reading's evidence is gone"
    assert attrs["hybrid.page.0.route"] == "digital"
    assert attrs["department"] == "finance"
    assert attrs["hybrid.status"] == "accepted"


def test_a_page_read_from_a_picture_ends_the_all_digital_claim():
    previous = {
        "ocr": "digital",
        "hybrid.page.0.route": "digital",
        "hybrid.page.1.route": "digital",
    }

    attrs = reread_page_attrs(previous, {"hybrid.route": "vlm", "hybrid.status": "accepted"}, 0, 2)

    assert attrs["ocr"] == "hybrid"
    assert attrs["hybrid.page.0.route"] == "vlm"


def test_a_reading_without_diagnostics_leaves_the_attrs_alone():
    previous = {"ocr": "paddle", "dpi": "200", "department": "finance"}

    assert reread_page_attrs(previous, {"ocr": "paddle"}, 0, 3) == previous


def test_a_single_page_document_keeps_its_document_level_keys():
    previous = {"hybrid.route": "fast", "hybrid.status": "accepted", "tag": "x"}

    attrs = reread_page_attrs(previous, {"hybrid.route": "vlm", "hybrid.status": "accepted"}, 0, 1)

    assert attrs == {"hybrid.route": "vlm", "hybrid.status": "accepted", "tag": "x"}
