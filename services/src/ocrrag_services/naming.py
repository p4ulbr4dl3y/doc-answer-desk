"""The name a reader sees, decided once for every surface that prints it.

The rule itself is `ocrrag_core.titles.document_display_name`; this module is the one place
the service layer calls it. The corpus cursor, the document DTO, the ingest report and the
CLI all read the result instead of restating the precedence — which is how the list and the
order it is sorted in came to give one document two names.
"""

from __future__ import annotations

from ocrrag_core import DocumentStat, IngestResult, document_display_name


def corpus_name(stat: DocumentStat) -> str:
    """The name of a store row: what the cursor prints and what `sort=title` orders by."""
    return document_display_name(
        title=stat.title,
        heading=stat.heading,
        source_name=stat.source_name,
        source=stat.source,
        document_id=stat.document_id,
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
    )
