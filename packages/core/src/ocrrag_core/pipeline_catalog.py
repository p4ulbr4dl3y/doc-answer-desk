"""Catalog use cases: what the store holds and what the connector can enumerate.

Reads and metadata edits live here because they share one reason to change: the shape of
the corpus as a caller sees it. Ingestion writes stay in `pipeline_ingest`, retrieval in
`pipeline_retrieval` and answering in `pipeline_answer`.
"""

# These modules are one implementation of `Pipeline`: private members are package-internal.
# pyright: reportPrivateUsage=false, reportUnusedFunction=false

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Mapping
from typing import TYPE_CHECKING
from urllib.parse import unquote

from .errors import ConfigError
from .types import Document, DocumentChunks, DocumentStat, RawDoc, SourceRef

if TYPE_CHECKING:
    from .pipeline import Pipeline


async def sources(pipeline: Pipeline) -> tuple[SourceRef, ...]:
    """Enumerate the corpus the connector was configured with.

    Discovery belongs to the connector: only it knows where the corpus lives and
    which files it accepts. The core owns the budget, deduplicates by uri and sorts,
    so a caller never depends on a plugin's iteration order.
    """
    connector = pipeline._need("connector")
    with pipeline._tracer.span("pipeline.sources", {"namespace": pipeline.namespace}):
        refs = await pipeline._stage(
            "connector", "discover", lambda: _collect(connector.discover())
        )
    unique: dict[str, SourceRef] = {}
    for ref in refs:
        if not ref.uri:
            raise ConfigError("connector returned a source without a uri")
        unique.setdefault(ref.uri, ref)
    return tuple(unique[uri] for uri in sorted(unique))


async def document_stats(pipeline: Pipeline) -> tuple[DocumentStat, ...]:
    """What this pipeline's namespace currently holds, one entry per document.

    The store owns the answer (ADR-0024); the pipeline only supplies the namespace it
    derived, so a caller cannot list another corpus by guessing an id.
    """
    store = pipeline._need("store")
    with pipeline._tracer.span("pipeline.document_stats", {"namespace": pipeline.namespace}):
        return await pipeline._stage(
            "store", "document_stats", lambda: store.document_stats(pipeline.namespace)
        )


async def document_by_hash(pipeline: Pipeline, content_hash: str) -> DocumentStat | None:
    """The indexed document for these bytes, if this namespace already has them.

    Upload uses it to skip OCR and embedding when the same file arrives twice; the
    hash is the identity, so the comparison is exact (ADR-0033).
    """
    if not content_hash:
        return None
    store = pipeline._need("store")
    with pipeline._tracer.span("pipeline.document_by_hash", {"namespace": pipeline.namespace}):
        return await pipeline._stage(
            "store",
            "document_by_hash",
            lambda: store.document_by_hash(pipeline.namespace, content_hash),
        )


async def document_stat(pipeline: Pipeline, document_id: str) -> DocumentStat | None:
    """One document's stored aggregate, or None when it is unknown (store@9)."""
    store = pipeline._need("store")
    with pipeline._tracer.span("pipeline.document_stat", {"namespace": pipeline.namespace}):
        return await pipeline._stage(
            "store",
            "document_stat",
            lambda: store.document_stat(pipeline.namespace, document_id),
        )


async def documents_by_source(pipeline: Pipeline, source: str) -> tuple[DocumentStat, ...]:
    """Documents whose connector source is `source`, ordered by id (store@9)."""
    if not source:
        return ()
    store = pipeline._need("store")
    with pipeline._tracer.span("pipeline.documents_by_source", {"namespace": pipeline.namespace}):
        return await pipeline._stage(
            "store",
            "documents_by_source",
            lambda: store.documents_by_source(pipeline.namespace, source),
        )


async def update_document_meta(
    pipeline: Pipeline,
    document_id: str,
    *,
    title: str | None = None,
    attrs: Mapping[str, str] | None = None,
) -> DocumentStat | None:
    """Rename and tag one document without re-reading its bytes (store@7).

    The namespace is the pipeline's own, so a caller cannot edit another corpus by
    guessing an id. `None` means this namespace does not hold the document; the
    store contract spells out the rename and tag rules (ADR-0036).
    """
    if not document_id:
        raise ConfigError("document_id is empty")
    if attrs and any(key.startswith(("hybrid.", "ocr.confidence.")) for key in attrs):
        raise ConfigError("OCR diagnostics cannot be edited as user tags")
    if attrs is not None and "owner" in attrs and attrs["owner"] != "*":
        # `owner` is stamped by the server (ADR-0075, F-20): the only caller-driven
        # transition is marking a document public, and only `corpus:admin` reaches
        # this with that value — the services layer refuses the rest first.
        raise ConfigError("owner is reserved: only '*' may be written")
    store = pipeline._need("store")
    with pipeline._tracer.span("pipeline.update_document_meta", {"namespace": pipeline.namespace}):
        return await pipeline._stage(
            "store",
            "update_document_meta",
            lambda: store.update_document_meta(
                pipeline.namespace, document_id, title=title, attrs=attrs
            ),
        )


async def delete_document(pipeline: Pipeline, document_id: str) -> int:
    """Remove a document from the index and from the canonical store.

    Citations already recorded in a session keep their stored snippet; the reader for
    a removed document has no pages and says so. Scoped by the pipeline's namespace,
    like every other read and write here.
    """
    if not document_id:
        raise ConfigError("document_id is empty")
    store = pipeline._need("store")
    with pipeline._tracer.span("pipeline.delete_document", {"namespace": pipeline.namespace}):
        return await pipeline._stage(
            "store",
            "delete_document",
            lambda: store.delete_document(pipeline.namespace, document_id),
        )


async def fetch_raw(pipeline: Pipeline, source: SourceRef) -> RawDoc:
    """The connector's bytes for a source, without OCR or indexing.

    A viewer needs the original file behind an indexed document; the connector owns
    the address, so the core exposes the fetch as a use case instead of letting an
    adapter reach into a plugin (ARCH007). Budgets and tracing apply as on ingest.
    """
    connector = pipeline._need("connector")
    with pipeline._tracer.span("pipeline.fetch_raw", {"namespace": pipeline.namespace}):
        return await pipeline._stage("connector", "fetch", lambda: connector.fetch(source))


async def source_hash(pipeline: Pipeline, source: SourceRef) -> str:
    """Hash the bytes a connector would fetch, without OCR or indexing them.

    A scan needs identity only: fetching is the connector's job, and hashing here
    keeps the comparison independent of a plugin's own ref attrs.
    """
    connector = pipeline._need("connector")
    with pipeline._tracer.span("pipeline.source_hash", {"namespace": pipeline.namespace}):
        raw = await pipeline._stage("connector", "fetch", lambda: connector.fetch(source))
    return raw.content_hash or _sha256(raw.data)


async def document_chunks(
    pipeline: Pipeline,
    document_id: str,
    *,
    page_from: int | None = None,
    page_to: int | None = None,
) -> DocumentChunks:
    """One document's chunks, optionally a page window: the evidence behind a citation.

    The store owns what it holds (ADR-0024), so a read is a store capability and not a
    cache of ingest output. Scope and window bounds are the caller's policy.
    """
    store = pipeline._need("store")
    with pipeline._tracer.span("pipeline.document_chunks", {"namespace": pipeline.namespace}):
        return await pipeline._stage(
            "store",
            "chunks",
            lambda: store.chunks(
                pipeline.namespace, document_id, page_from=page_from, page_to=page_to
            ),
        )


async def document(
    pipeline: Pipeline,
    document_id: str,
    *,
    page_from: int | None = None,
    page_to: int | None = None,
) -> Document | None:
    """The canonical document, or None when the store has no pages for it.

    The store owns what it holds (ADR-0024); this is the read side of ingest that a
    reader needs, and it is deliberately not derived from chunks: overlap and table
    cuts are chunking artefacts, not document content (ADR-0031). The optional window
    keeps a reader from loading pages it will not show (PERF-12).
    """
    store = pipeline._need("store")
    with pipeline._tracer.span("pipeline.document", {"namespace": pipeline.namespace}):
        return await pipeline._stage(
            "store",
            "document",
            lambda: store.document(
                pipeline.namespace, document_id, page_from=page_from, page_to=page_to
            ),
        )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source_name(uri: str) -> str:
    """Human-facing name of a source: the decoded basename, never a path.

    Connectors name sources with uris (`subset30/act.pdf`, `scan%20final.pdf`); a list
    that shows a uri shows an address. Percent-decoding happens once, here, so no client
    has to guess whether the name is encoded.
    """
    name = unquote(uri.replace("\\", "/").rsplit("/", 1)[-1])
    return name or uri


async def _collect(refs: AsyncIterator[SourceRef]) -> tuple[SourceRef, ...]:
    """Drain a connector's discovery stream, so it fits the budgeted `_stage` contract."""
    return tuple([ref async for ref in refs])
