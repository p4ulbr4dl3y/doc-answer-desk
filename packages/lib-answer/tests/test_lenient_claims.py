"""A citation listed beside the prose still quotes the place that supports the answer."""

from __future__ import annotations

from ocrrag_core import Hit
from ocrrag_core.types import Chunk
from ocrrag_lib_answer import resolve_citations_lenient

RULE = (
    "8. Старт проекта\n"
    + "8.1. Аккаунт-менеджер отправляет запрос на назначение ресурсов на этап реализации. " * 4
    + "8.3. Приступать к выполнению работ без подписанного договора запрещается.\n"
    + "8.4. При необходимости старта работ до подписания договора АМ получает согласование."
)


def _hit(chunk_id: str, text: str) -> Hit:
    chunk = Chunk(id=chunk_id, document_id="doc", text=text, order=0, page_from=0, page_to=0)
    return Hit(chunk=chunk, score=1.0, score_kind="rerank", source="doc.docx")


def test_an_unmarked_citation_is_cut_around_what_the_answer_says() -> None:
    answer = "Приступать к выполнению работ без подписанного договора запрещается."
    citations, _ = resolve_citations_lenient(["c1"], {"c1": _hit("c1", RULE)}, text=answer)
    assert citations[0].claim == answer
    assert "без подписанного договора запрещается" in citations[0].snippet
