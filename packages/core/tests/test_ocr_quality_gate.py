"""Explicit low-quality OCR cannot reach indexing or lose its status via page OCR."""

from collections.abc import Mapping

import pytest
from helpers import DOC_URI, make_registry, make_spec
from ocrrag_core import ConfigError, OcrFailed, Pipeline, SourceRef
from ocrrag_core.attrs import merge_user_attrs, user_attrs
from ocrrag_core.testing import FakeChunker, FakeEmbedder, FakeOcr, FakeStore


class QualityOcr(FakeOcr):
    attrs: dict[str, str]

    def __init__(self) -> None:
        super().__init__()
        self.attrs = {}

    async def to_document(self, raw):
        doc = await super().to_document(raw)
        return doc.model_copy(update={"attrs": dict(self.attrs)})


class CountingChunker(FakeChunker):
    calls = 0

    async def chunk(self, doc, opts):
        self.calls += 1
        return await super().chunk(doc, opts)


class CountingEmbedder(FakeEmbedder):
    calls = 0

    async def embed(self, texts, opts, *, kind="document"):
        self.calls += 1
        return await super().embed(texts, opts, kind=kind)


@pytest.fixture
async def pipeline():
    built = await Pipeline.build(
        make_spec(),
        make_registry(
            ocr={"fake": QualityOcr},
            chunker={"fake": CountingChunker},
            embedder={"fake": CountingEmbedder},
        ),
    )
    try:
        yield built
    finally:
        await built.aclose()


@pytest.mark.parametrize(
    "attrs",
    [
        {"hybrid.status": "needs_review"},
        {"hybrid.status": "failed"},
        {"hybrid.status": ""},
        {"hybrid.status": "unknown-private-content"},
        {"hybrid.page.1.status": "needs_review"},
        {"hybrid.status": "accepted", "hybrid.page.1.status": "needs_review"},
    ],
)
async def test_rejected_before_any_index_work(pipeline, attrs):
    pipeline.part("ocr").attrs = attrs
    events = []
    with pytest.raises(OcrFailed, match="quality requires review") as caught:
        await pipeline.ingest_document(SourceRef(uri=DOC_URI), progress=events.append)
    assert "unknown-private-content" not in str(caught.value)
    assert pipeline.part("chunker").calls == 0
    assert pipeline.part("embedder").calls == 0
    assert await pipeline.part("store").count(pipeline.namespace) == 0
    assert await pipeline.document_stats() == ()
    assert [str(event.stage) for event in events] == ["ocr"]


@pytest.mark.parametrize(
    "attrs",
    [
        {},
        {"hybrid.status": "accepted"},
        {
            "hybrid.status": "accepted",
            "hybrid.page.0.status": "accepted",
        },
    ],
)
async def test_accepted_and_legacy_engines_still_index(pipeline, attrs):
    pipeline.part("ocr").attrs = attrs
    doc = await pipeline.ingest(SourceRef(uri=DOC_URI))
    assert await pipeline.document(doc.id) is not None
    assert pipeline.part("chunker").calls == 1
    assert pipeline.part("embedder").calls == 1


async def test_failed_reread_does_not_replace_previous_index(pipeline):
    old = await pipeline.ingest(SourceRef(uri=DOC_URI))
    store: FakeStore = pipeline.part("store")
    previous_count = await store.count(pipeline.namespace)
    pipeline.part("ocr").attrs = {"hybrid.status": "needs_review"}
    with pytest.raises(OcrFailed):
        await pipeline.ingest_document(SourceRef(uri=DOC_URI), attrs={"hybrid.status": "accepted"})
    assert await pipeline.document(old.id) == old
    assert await store.count(pipeline.namespace) == previous_count
    assert pipeline.part("chunker").calls == 1
    assert pipeline.part("embedder").calls == 1


async def test_reindex_of_preexisting_flagged_document_is_blocked(pipeline):
    old = await pipeline.ingest(SourceRef(uri=DOC_URI))
    # Simulate a legacy row created before this admission policy existed.
    store: FakeStore = pipeline.part("store")
    await store.update_document_meta(
        pipeline.namespace, old.id, attrs={"hybrid.status": "needs_review"}
    )
    with pytest.raises(OcrFailed):
        await pipeline.reindex_document(old.id)
    assert pipeline.part("chunker").calls == 1
    assert pipeline.part("embedder").calls == 1


async def test_region_and_page_reread_cannot_discard_failure_metadata(pipeline):
    old = await pipeline.ingest(SourceRef(uri=DOC_URI))
    pipeline.part("ocr").attrs = {"hybrid.status": "needs_review"}
    with pytest.raises(OcrFailed):
        await pipeline.recognize_page(b"readable but uncertain text")
    with pytest.raises(OcrFailed):
        await pipeline.reread_page(old.id, 0, b"readable but uncertain text")
    assert await pipeline.document(old.id) == old
    assert pipeline.part("chunker").calls == 1


@pytest.mark.parametrize("value", ["accepted", "needs_review", ""])
async def test_metadata_edit_is_not_an_approval_or_deletion_bypass(pipeline, value):
    old = await pipeline.ingest(SourceRef(uri=DOC_URI))
    with pytest.raises(ConfigError, match="cannot be edited"):
        await pipeline.update_document_meta(old.id, attrs={"hybrid.page.0.status": value})
    assert await pipeline.document(old.id) == old
    await pipeline.update_document_meta(old.id, attrs={"department": "finance"})
    assert (await pipeline.document(old.id)).attrs["department"] == "finance"


async def test_fresh_quality_diagnostics_survive_previous_user_attrs(pipeline):
    pipeline.part("ocr").attrs = {"hybrid.status": "accepted"}
    result = await pipeline.ingest_document(
        SourceRef(uri=DOC_URI),
        attrs={
            "hybrid.status": "needs_review",
            "hybrid.page.0.status": "failed",
            "department": "finance",
        },
    )
    assert result.document.attrs == {"hybrid.status": "accepted", "department": "finance"}
    assert all(not any(key.startswith("hybrid.") for key in c.attrs) for c in result.chunks)
    assert all(c.attrs["department"] == "finance" for c in result.chunks)


def test_hybrid_diagnostics_are_provenance_not_user_tags():
    old: Mapping[str, str] = {
        "hybrid.status": "accepted",
        "hybrid.reasons": "complex_layout",
        "tag": "x",
    }
    assert user_attrs(old) == {"tag": "x"}
    fresh = {"hybrid.status": "needs_review"}
    assert merge_user_attrs(fresh, old) == {"hybrid.status": "needs_review", "tag": "x"}


async def test_persist_candidate_cannot_bypass_gate(pipeline):
    old = await pipeline.ingest(SourceRef(uri=DOC_URI))
    flagged = old.model_copy(update={"attrs": {"hybrid.status": "needs_review"}})
    # Visible corrections must not hide the persisted machine candidate's status.
    with pytest.raises(OcrFailed):
        await pipeline._index(old, lambda stage: None, persist=flagged)
    assert pipeline.part("chunker").calls == 1


async def test_recognizer_evidence_is_not_editable_as_tags(pipeline):
    old = await pipeline.ingest(SourceRef(uri=DOC_URI))
    with pytest.raises(ConfigError, match="cannot be edited"):
        await pipeline.update_document_meta(
            old.id, attrs={"ocr.confidence.page.0.numeric_min": "1.0"}
        )
    assert await pipeline.document(old.id) == old
