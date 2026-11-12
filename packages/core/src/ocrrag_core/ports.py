"""Ports: the only contract between core and plugins.

Every plugin declares: name, protocol_version ("<port>@N"), settings_model, capabilities.
Lifecycle is uniform: setup(config: BaseModel, deps: PluginDeps) -> aclose().
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Collection, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Final, Protocol, runtime_checkable

from pydantic import BaseModel

from .types import (
    Answer,
    AnswerOptions,
    Capabilities,
    Chunk,
    ChunkOptions,
    ChunkVec,
    ConnectorInfo,
    Document,
    DocumentChunks,
    DocumentStat,
    Embedding,
    EmbedKind,
    EmbedOptions,
    Hit,
    RawDoc,
    RerankOptions,
    RetrievalRequest,
    SourceRef,
    StoreFilter,
)


@runtime_checkable
class Plugin(Protocol):
    """Common part of every port."""

    name: str
    protocol_version: str
    settings_model: type[BaseModel]
    capabilities: Capabilities

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None: ...

    async def aclose(self) -> None: ...


#: The owner the services layer fenced this request into (ADR-0075). A store that
#: enforces RLS reads it per transaction (`SET LOCAL ocrrag.owner`); `None` means
#: the deployment runs `single` and no second layer applies. The core never sets it:
#: the variable is the seam, not the policy.
current_tenant_owner: Final[ContextVar[str | None]] = ContextVar(
    "ocrrag_tenant_owner", default=None
)


@runtime_checkable
class Connector(Plugin, Protocol):
    """Enumerates and fetches raw bytes. No parsing, no OCR."""

    def describe(self) -> ConnectorInfo: ...

    def discover(self) -> AsyncIterator[SourceRef]: ...

    async def fetch(self, ref: SourceRef) -> RawDoc: ...


@runtime_checkable
class OcrEngine(Plugin, Protocol):
    """Whole document -> typed blocks. Rasterization and text-layer shortcuts live here."""

    async def to_document(self, raw: RawDoc) -> Document: ...


@runtime_checkable
class Chunker(Plugin, Protocol):
    """Document -> ordered chunks. Must be deterministic for the same input and options."""

    async def chunk(self, doc: Document, opts: ChunkOptions) -> list[Chunk]: ...


@runtime_checkable
class Contextualizer(Plugin, Protocol):
    """Chunk -> the same chunk with a situating prefix, before embedding and indexing.

    Runs on the ingest path between `chunker` and `embedder`. This is what makes
    contextual retrieval possible: a chunk such as "revenue grew 3%" is useless to a
    dense or lexical index until it says which company and which quarter it is about.

    The contract is narrow on purpose: ids, order, page spans and `document_id` are
    preserved, `text` only grows by a prefix, everything else is untouched. Prepending to
    `text` (instead of a separate field) keeps one indexable string, so a store that knows
    nothing about this stage still indexes the context for both vectors and BM25.
    """

    async def contextualize(self, doc: Document, chunks: Sequence[Chunk]) -> list[Chunk]: ...


@runtime_checkable
class Embedder(Plugin, Protocol):
    """Texts -> vectors. `dim` must match the store index dimensionality.

    `kind` is not decoration: asymmetric models embed a question differently from a
    passage (instruction prefix, different prompt template). Both kinds must live in
    the same vector space and return the same `dim`.
    """

    dim: int

    async def embed(
        self,
        texts: Sequence[str],
        opts: EmbedOptions,
        *,
        kind: EmbedKind = "document",
    ) -> list[Embedding]: ...


@runtime_checkable
class Store(Plugin, Protocol):
    """Vector store. Upsert must be idempotent per chunk id."""

    dim: int

    async def upsert(self, ns: str, items: Sequence[ChunkVec]) -> None: ...

    async def query(
        self,
        ns: str,
        vec: Embedding,
        k: int,
        flt: StoreFilter | None = None,
    ) -> list[Hit]: ...

    async def replace_document(
        self,
        ns: str,
        document_id: str,
        items: Sequence[ChunkVec],
        *,
        source: str = "",
        document: Document | None = None,
    ) -> None:
        """Atomically swap all chunks of a document. Empty `items` means delete.

        Either the new chunks are visible or the old ones stay: no window where the
        document has disappeared. This is what `ingest` relies on. `source` is the
        connector uri of the document, stored beside its chunks so `document_stats` and
        `chunks` can name it; an empty `items` deletes the document and its source.

        `document` is the canonical OCR result: pages, typed blocks, structured tables and
        the document's own title. A store that keeps it makes the document - not its
        chunking - the system of record, so `document()` can return text that no chunk
        boundary or overlap has touched (ADR-0031). It is optional so a caller that only
        indexes chunks still works; a store must keep it when given and drop it together
        with the chunks, in the same transaction.

        A swap is the same document, not a new one: `DocumentStat.added_at` is set by the
        write that first makes the document visible (`upsert` included) and a later swap
        keeps it (store@10, ADR-0095). Only a delete - `delete_document` or an empty
        `items` - ends it, so a document that comes back afterwards is new again.
        """
        ...

    async def document(
        self,
        ns: str,
        document_id: str,
        *,
        page_from: int | None = None,
        page_to: int | None = None,
    ) -> Document | None:
        """The canonical document stored by `replace_document(..., document=...)`.

        Pages are ordered by `Page.index`, blocks by `Page.blocks` order; `title`,
        `source_name`, `content_hash` and `media_type` come from the stored metadata. An
        unknown document, or one ingested before the store kept canonical pages, yields
        `None`: the caller can fall back to `chunks` instead of showing a document that does
        not exist.

        `page_from`/`page_to` are the same inclusive zero-based window `chunks` accepts
        (store@9): a reader opening page 40 of a 168-page scan should not load the other
        167 pages. Both bounds are optional, so a caller that needs the whole document
        keeps the old behaviour.
        """
        ...

    async def document_by_hash(self, ns: str, content_hash: str) -> DocumentStat | None:
        """The document whose bytes hash to `content_hash`, or None.

        This is what makes an upload idempotent without re-running OCR: the caller hashes
        the bytes it already holds and asks whether this index has seen them. An empty
        hash never matches. Rows written before store@6 carry no hash and are invisible
        here, which is why the default is empty rather than a constraint failure.
        """
        ...

    async def update_document_meta(
        self,
        ns: str,
        document_id: str,
        *,
        title: str | None = None,
        attrs: Mapping[str, str] | None = None,
    ) -> DocumentStat | None:
        """Change a document's name and tags without re-reading its bytes (store@7).

        `title=None` leaves the name alone; any other value replaces it and marks
        `title_source` as `"uploader"`, while `heading` keeps the OCR heading (ADR-0033).
        An empty title clears the name and its provenance instead of recording a blank
        uploader title.

        `attrs=None` leaves the tags alone. Otherwise the mapping is merged into the
        document's `attrs` *and* into every chunk's `attrs`, in one transaction: a tag
        that reached only the document row would change the corpus listing but not
        `StoreFilter(attrs=...)`, which reads chunks. A key with an empty value deletes
        that tag. Chunk keys written by the chunker (`split`, `deduped_header_rows`, …)
        survive the merge; only the keys named in `attrs` change.

        Returns the document's fresh `DocumentStat`. An unknown document, or one the
        store knows only as chunks (no canonical metadata row), yields `None`: there is
        no document to name, exactly as `document()` reports it (ADR-0036).
        """
        ...

    async def delete_document(self, ns: str, document_id: str) -> int: ...

    async def count(self, ns: str) -> int: ...

    async def document_stats(self, ns: str) -> tuple[DocumentStat, ...]:
        """One row per document in `ns`, ordered by `document_id`.

        This is the read side of ingest: a caller that may filter by `document_ids` needs
        a way to learn them. Aggregates come from stored chunks, so the answer can never
        disagree with what `query` can return. An empty namespace yields an empty tuple,
        not an error. Every row carries `added_at`, timezone-aware (store@10).
        """
        ...

    async def document_stat(self, ns: str, document_id: str) -> DocumentStat | None:
        """One document's stored aggregate, or None when it is unknown (store@9)."""
        ...

    async def documents_by_source(self, ns: str, source: str) -> tuple[DocumentStat, ...]:
        """Documents whose connector source is `source`, ordered by id (store@9)."""
        ...

    async def chunks(
        self,
        ns: str,
        document_id: str,
        *,
        page_from: int | None = None,
        page_to: int | None = None,
    ) -> DocumentChunks:
        """Chunks of one document, ordered by `Chunk.order`, optionally a page window.

        `page_from`/`page_to` are inclusive, zero-based and match `Chunk.page_from`/
        `page_to`. A chunk is selected when its span overlaps the window, so reading a
        citation shows everything on that page rather than only chunks starting there.
        An unknown document or namespace yields an empty `DocumentChunks`, not an error.
        """
        ...


@runtime_checkable
class LexicalIndex(Plugin, Protocol):
    """Lexical search over chunk text: a capability of `Store`, not a composed stage.

    The core composes stages from `STAGE_KINDS`; `lexical` is not there, so it has no
    entry point and no place in a spec. In hybrid mode the pipeline requires the store
    object to implement this protocol and calls it directly, which is what keeps vectors,
    text and the lexical index in one transaction.

    A separate engine (Tantivy, ParadeDB) could implement it, but then the core would
    have to write two indexes on every ingest and keep them in sync. That is the
    orchestration this capability exists to avoid (ADR-0019).
    """

    async def search_lexical(
        self,
        ns: str,
        query: str,
        k: int,
        flt: StoreFilter | None = None,
    ) -> list[Hit]: ...

    async def count_lexical(self, ns: str) -> int: ...


@runtime_checkable
class Retriever(Plugin, Protocol):
    """Exotic retrieval strategies (hybrid, multi-vector, parent-doc).

    Default dense retrieval is composed by core from embedder + store; this port is opt-in.
    """

    async def retrieve(self, req: RetrievalRequest) -> list[Hit]: ...


@runtime_checkable
class Reranker(Plugin, Protocol):
    async def rerank(self, query: str, hits: Sequence[Hit], opts: RerankOptions) -> list[Hit]: ...


@runtime_checkable
class Answerer(Plugin, Protocol):
    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer: ...


@runtime_checkable
class SearchFn(Protocol):
    """Retrieval facade injected into plugins that need to search from inside a loop.

    Not a port: no registry entry, no protocol version, implemented by the core pipeline.
    This is what lets an agentic answerer run several searches without the core having
    an `if agentic:` branch.
    """

    async def __call__(
        self,
        query: str,
        k: int | None = None,
        flt: StoreFilter | None = None,
    ) -> list[Hit]: ...


class MultiSearchFn(Protocol):
    """Several reformulations in one retrieval, fused before the model sees them.

    Not a port either. It exists because a model handed three independent result lists
    merges them badly: it reads the first and ignores the rest. Fusion and reranking
    belong on the server, where `anchor` - the actual question - stays the rerank query
    while the paraphrases only widen the pool.

    `exclude` is how a second pass walks down the ranking: chunks the model has already
    been shown are dropped before truncation, so a repeated query returns the next slice
    instead of the same eight fragments with new labels.
    """

    async def __call__(
        self,
        queries: Sequence[str],
        k: int | None = None,
        flt: StoreFilter | None = None,
        *,
        anchor: str | None = None,
        exclude: Collection[str] = (),
    ) -> list[Hit]: ...


@dataclass(frozen=True, slots=True)
class PluginDeps:
    """Capabilities the core injects into `setup()`, never a bag of every plugin.

    A field is populated only when `STAGE_KINDS[port].injects` names it. The type is a
    frozen dataclass, not a mapping: a plugin reads `deps.search`, the checker sees
    `SearchFn | None`, and a stage that declares no injection gets a `None` it cannot
    mistake for a working capability. ARCH032 keeps this class and the stage table in
    step, so a new dependency cannot be added to one without the other.
    """

    # `answerer`: retrieval facades the core implements over this pipeline.
    search: SearchFn | None = None
    search_many: MultiSearchFn | None = None
    # `retriever`: an alternative retrieval stage builds on the configured store.
    store: Store | None = None


PORTS: dict[str, type] = {
    "connector": Connector,
    "ocr": OcrEngine,
    "chunker": Chunker,
    "contextualizer": Contextualizer,
    "embedder": Embedder,
    "store": Store,
    "lexical": LexicalIndex,
    "retriever": Retriever,
    "reranker": Reranker,
    "answerer": Answerer,
}

# The major version this core implements per port. A bump is a contract change: new
# members, a conformance assertion, a docs/contracts page and an ADR (store@2 = ADR-0024,
# store@3 = ADR-0029, store@4 = ADR-0031, store@5 = ADR-0032, store@6 = ADR-0033,
# store@7 = ADR-0036, store@10 = ADR-0095).
PROTOCOL_MAJOR: dict[str, int] = {port: 2 for port in PORTS} | {"store": 10}
