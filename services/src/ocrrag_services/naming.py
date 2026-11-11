"""The name a reader sees, decided once for every surface that prints it.

The rule itself is `ocrrag_core.titles.document_display_name`; this module is the one place
the service layer calls it. The corpus cursor, the document DTO, the ingest report and the
CLI all read the result instead of restating the precedence — which is how the list and the
order it is sorted in came to give one document two names.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ocrrag_core import (
    Answer,
    Citation,
    DocumentStat,
    IngestResult,
    document_display_name,
)

if TYPE_CHECKING:
    from .service import PipelineService


def corpus_name(stat: DocumentStat) -> str:
    """The name of a store row: what the cursor prints and what `sort=title` orders by."""
    return document_display_name(
        title=stat.title,
        heading=stat.heading,
        source_name=stat.source_name,
        source=stat.source,
        document_id=stat.document_id,
        title_source=stat.title_source,
    )


def ingested_name(result: IngestResult) -> str:
    """The name of a document an ingest just reported, for a job card."""
    document = result.document
    return document_display_name(
        title=document.title,
        heading=document.heading,
        source_name=document.source_name,
        source=document.source,
        document_id=document.id,
        title_source=document.title_source,
    )


async def named_citations(service: PipelineService, answer: Answer) -> Answer:
    """The answer with every citation carrying its document's name and page count.

    A dialogue with twelve sources used to make twelve requests — `GET /documents/{id}/pages`
    with the window `0..0` — for two values the server already had. The stat is read once
    per document here, and through the same naming rule every other screen uses.

    A document that no longer exists keeps an empty name rather than failing the answer: a
    reader opens old dialogues after the file is gone, and the dock already says so.
    """
    if not answer.citations:
        return answer
    stats: dict[str, DocumentStat | None] = {}
    for item in answer.citations:
        if item.document_id not in stats:
            stats[item.document_id] = await service._pipeline.document_stat(item.document_id)
    cited: list[Citation] = []
    for item in answer.citations:
        stat = stats.get(item.document_id)
        if stat is None:
            cited.append(item)
            continue
        cited.append(
            item.model_copy(
                update={"document_title": corpus_name(stat), "page_count": stat.page_count}
            )
        )
    return answer.model_copy(update={"citations": tuple(cited)})
