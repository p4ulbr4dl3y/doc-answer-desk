"""Pure functions: fusion, packing, metrics. These define behaviour, so they are tested hard."""

from __future__ import annotations

import pytest
from ocrrag_core import (
    document_display_name,
    estimate_tokens,
    heading_offer,
    reciprocal_rank_fusion,
)
from ocrrag_core.eval import (
    citation_precision,
    mean_reciprocal_rank,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
)
from ocrrag_core.packing import dedupe_by_document, pack, reorder_for_context
from ocrrag_core.types import Chunk, Hit


def hit(chunk_id: str, score: float = 1.0, doc_id: str | None = None, text: str = "t") -> Hit:
    chunk = Chunk(
        id=chunk_id,
        document_id=doc_id or chunk_id.split(":")[0],
        text=text,
        order=0,
        page_from=0,
        page_to=0,
    )
    return Hit(chunk=chunk, score=score)


# --- fusion ----------------------------------------------------------------


def test_rrf_prefers_chunks_ranked_high_by_both_lists():
    dense = [hit("a:1"), hit("a:2"), hit("a:3")]
    lexical = [hit("a:2"), hit("a:9")]
    fused = reciprocal_rank_fusion([dense, lexical], k=60)
    assert fused[0].chunk.id == "a:2", "chunk in both lists must win"
    assert {h.chunk.id for h in fused} == {"a:1", "a:2", "a:3", "a:9"}


def test_rrf_is_scale_free():
    """A BM25 score of 12.3 must not dominate a cosine of 0.81."""
    big = [hit("a:1", score=12.3), hit("a:2", score=0.5)]
    small = [hit("a:3", score=0.81), hit("a:1", score=0.3)]
    fused = reciprocal_rank_fusion([big, small], k=60)
    assert fused[0].chunk.id == "a:1"


def test_rrf_weights_and_validation():
    dense = [hit("a:1")]
    lexical = [hit("a:2")]
    weighted = reciprocal_rank_fusion([dense, lexical], k=60, weights=[1.0, 0.0])
    assert weighted[0].chunk.id == "a:1"
    with pytest.raises(ValueError, match="weights"):
        reciprocal_rank_fusion([dense], k=60, weights=[1.0, 1.0])
    with pytest.raises(ValueError, match="rrf k"):
        reciprocal_rank_fusion([dense], k=0)


# --- packing ---------------------------------------------------------------


def test_dedupe_limits_chunks_per_document():
    hits = [hit("a:1"), hit("a:2"), hit("a:3"), hit("b:1")]
    kept = dedupe_by_document(hits, max_per_document=2)
    assert [h.chunk.id for h in kept] == ["a:1", "a:2", "b:1"]


def test_dedupe_zero_disables_limit():
    hits = [hit("a:1"), hit("a:2")]
    assert len(dedupe_by_document(hits, max_per_document=0)) == 2


def test_reorder_puts_strongest_at_edges():
    hits = [hit(f"a:{i}") for i in range(5)]
    reordered = reorder_for_context(hits)
    assert reordered[0].chunk.id == "a:0"
    assert reordered[-1].chunk.id == "a:1"
    assert {h.chunk.id for h in reordered} == {h.chunk.id for h in hits}


def test_pack_keeps_small_lists_untouched():
    hits = [hit("a:1"), hit("a:2")]
    assert pack(hits, max_per_document=3, reorder=True) == hits


def test_estimate_tokens_is_monotonic():
    assert estimate_tokens("") == 1
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("a" * 400) > estimate_tokens("a" * 40)


def test_estimate_tokens_counts_cyrillic_denser_than_latin():
    latin = estimate_tokens("a" * 400)
    cyrillic = estimate_tokens("я" * 400)
    assert latin == 100
    assert cyrillic >= 160, "400 Cyrillic chars must be ~160 tokens, not 100"
    assert estimate_tokens("я" * 400) > estimate_tokens("a" * 400)


# --- metrics ---------------------------------------------------------------


def test_recall_and_precision():
    assert recall_at_k(["a", "b", "c"], {"b", "z"}, 3) == 0.5
    assert recall_at_k(["a"], {"a"}, 1) == 1.0
    assert recall_at_k(["a"], set(), 1) == 0.0
    assert precision_at_k(["a", "b"], {"a"}, 2) == 0.5
    assert precision_at_k(["a"], {"a"}, 0) == 0.0


def test_reciprocal_rank_and_mrr():
    assert reciprocal_rank(["x", "a"], {"a"}) == 0.5
    assert reciprocal_rank(["x"], {"a"}) == 0.0
    assert mean_reciprocal_rank([["a"], ["x", "b"]], [{"a"}, {"b"}]) == pytest.approx(0.75)
    with pytest.raises(ValueError, match="relevance list"):
        mean_reciprocal_rank([["a"]], [])


def test_ndcg_rewards_higher_grades():
    grades = {"a": 3.0, "b": 1.0}
    perfect = ndcg_at_k(grades, ["a", "b"], 2)
    swapped = ndcg_at_k(grades, ["b", "a"], 2)
    assert perfect == pytest.approx(1.0)
    assert swapped < perfect
    assert ndcg_at_k({}, [], 1) == 0.0


def test_citation_precision():
    assert citation_precision(["a", "b"], {"a"}) == 0.5
    assert citation_precision([], {"a"}) == 0.0


class TestOneNamePerDocument:
    """The precedence the browser, the corpus cursor and the CLI each used to spell out.

    They disagreed: the browser read the OCR heading second, the cursor sorted without it,
    so a document named only by its heading was listed under the heading and ordered as if
    it had no name at all.
    """

    def test_a_typed_title_wins_over_the_file_and_what_the_ocr_read(self):
        assert (
            document_display_name("Акт приёма", "АКТ", "scan.pdf", title_source="uploader")
            == "Акт приёма"
        )

    def test_what_the_ocr_read_is_not_a_name_while_there_is_a_file(self):
        """A heading is the page's words: the letterhead as often as the title (ADR-0091)."""
        assert document_display_name("АКТ", "АКТ", "scan.pdf", title_source="ocr") == "scan.pdf"
        assert document_display_name("", "АКТ", "scan.pdf", title_source="") == "scan.pdf"

    def test_a_title_of_unknown_provenance_is_what_the_ocr_read(self):
        """A row that predates `title_source` was named by OCR: nobody typed it."""
        assert document_display_name("АКТ", "", "scan.pdf", title_source="") == "scan.pdf"

    def test_the_heading_names_a_document_that_has_no_file(self):
        assert document_display_name("", "АКТ", title_source="ocr") == "АКТ"
        assert document_display_name("АКТ", "", title_source="ocr") == "АКТ"

    def test_a_file_name_is_its_last_segment_on_either_platform(self):
        assert document_display_name(source_name="a/b/scan.pdf", title_source="") == "scan.pdf"
        assert document_display_name(source="a\\b\\scan.pdf", title_source="") == "scan.pdf"

    def test_the_id_is_the_last_honest_answer(self):
        assert document_display_name(document_id="3f2c", title_source="") == "3f2c"

    def test_a_slug_is_not_prettified_into_a_name(self):
        assert document_display_name(source_name="   ", title_source="") == ""

    def test_a_connector_key_is_reduced_to_its_file(self):
        assert (
            document_display_name(source="s3://bucket/pipeline__host__act-41.pdf", title_source="")
            == "act-41.pdf"
        )


class TestHeadingOffer:
    """The heading is offered until a person names the document (ADR-0091)."""

    def test_an_unnamed_document_offers_its_heading(self):
        assert heading_offer("Договор аренды", "ocr", "Договор  аренды ") == "Договор аренды"

    def test_a_row_without_a_heading_column_offers_its_ocr_title(self):
        assert heading_offer("Договор аренды", "", "") == "Договор аренды"

    def test_a_typed_name_ends_the_offer_even_when_it_is_the_heading(self):
        assert heading_offer("Договор аренды", "uploader", "Договор аренды") == ""
        assert heading_offer("Мой акт", "uploader", "Договор аренды") == ""

    def test_a_heading_that_is_not_a_title_is_not_offered(self):
        assert heading_offer("", "", "2024") == ""
        assert heading_offer("", "", "") == ""
