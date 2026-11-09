"""Search deduplication preserves rank and never merges different places."""

from typing import cast

from ocrrag_core import Chunk, Hit
from ocrrag_services import LOCAL_PRINCIPAL, PipelineService
from ocrrag_services.search_windows import distinct_windows
from ocrrag_services.use_cases.ask import search


def hit(id: str, text: str, *, doc: str = "one", page: int = 1) -> Hit:
    return Hit(
        chunk=Chunk(id=id, document_id=doc, text=text, order=0, page_from=page, page_to=page),
        score=1.0,
        score_kind="cosine",
    )


def test_duplicates_are_skipped_before_limit_and_per_document_quota():
    hits = [
        hit("a", "Оплата по договору"),
        hit("b", "Оплата по договору"),
        hit("c", "Другие условия оплаты"),
        hit("d", "Оплата по договору", doc="two"),
    ]
    result = distinct_windows(hits, "оплата", limit=3, max_per_document=2)
    assert [item.chunk_id for item in result] == ["a", "c", "d"]


def test_different_pages_and_short_common_prefix_are_not_duplicates():
    hits = [
        hit("a", "Общие условия. Первая часть."),
        hit("b", "Общие условия. Вторая часть."),
        hit("c", "Общие условия. Первая часть.", page=2),
    ]
    assert len(distinct_windows(hits, "условия", limit=3, max_per_document=None)) == 3


def test_long_shared_boundary_is_one_window():
    shared = "поставка " * 12
    hits = [hit("a", "Первое " + shared), hit("b", shared + "второе")]
    assert len(distinct_windows(hits, "", limit=2, max_per_document=None)) == 1


async def test_search_fetches_bounded_reserve_to_fill_the_requested_limit():
    class Pipeline:
        async def retrieve(self, query, *, k, candidates, flt):
            self.k = k
            return [
                hit("a", "Одинаковый текст"),
                hit("b", "Одинаковый текст"),
                hit("c", "Другой текст"),
            ]

    class Service:
        _pipeline = Pipeline()

    service = Service()
    result = await search(cast(PipelineService, service), LOCAL_PRINCIPAL, "текст", k=2)
    assert service._pipeline.k == 4
    assert [item.chunk_id for item in result] == ["a", "c"]


async def test_explicit_candidate_budget_is_respected():
    class Pipeline:
        async def retrieve(self, query, *, k, candidates, flt):
            self.received = (k, candidates)
            return []

    class Service:
        _pipeline = Pipeline()

    service = Service()
    await search(cast(PipelineService, service), LOCAL_PRINCIPAL, "текст", k=3, candidates=7)
    assert service._pipeline.received == (7, 7)
