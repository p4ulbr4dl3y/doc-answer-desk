"""Reference in-memory plugins. Shipped so plugin authors can test without infra.

These are fakes: deterministic, no I/O. They are also the subject of the conformance
self-test in `packages/core/tests/test_conformance.py`.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import AsyncIterator, Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from ocrrag_core.ports import PluginDeps

from ..plain import plain_text
from ..ports import Store
from ..types import (
    Answer,
    AnswerOptions,
    BBox,
    Block,
    Capabilities,
    Chunk,
    ChunkOptions,
    ChunkVec,
    Citation,
    ConnectorInfo,
    Document,
    DocumentChunks,
    DocumentStat,
    Embedding,
    EmbedKind,
    EmbedOptions,
    Hit,
    Page,
    RawDoc,
    RerankOptions,
    RetrievalRequest,
    SourceRef,
    StoreFilter,
    TableCell,
    TableData,
    TableRow,
)

PAGE_W = 1000
PAGE_H = 1000
PAGE_BREAK = "\f"


class FakeSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    note: str = ""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _tokens(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


_TABLE_RE = re.compile(r"<table\b[^>]*>(.*?)</table\s*>", re.IGNORECASE | re.DOTALL)
_ROW_RE = re.compile(r"<tr\b[^>]*>(.*?)</tr\s*>", re.IGNORECASE | re.DOTALL)
_CELL_RE = re.compile(
    r"<t(?P<tag>[dh])\b(?P<attrs>[^>]*)>(?P<body>.*?)</t(?P=tag)\s*>",
    re.IGNORECASE | re.DOTALL,
)
_SPAN_RE = re.compile(r"(rowspan|colspan)\s*=\s*[\"']?(\d+)", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")


def _table_cell(match: re.Match[str]) -> TableCell:
    spans = {name.lower(): max(1, int(value)) for name, value in _SPAN_RE.findall(match["attrs"])}
    return TableCell(
        text=" ".join(_TAG_RE.sub(" ", match["body"]).split()),
        rowspan=spans.get("rowspan", 1),
        colspan=spans.get("colspan", 1),
        header=match["tag"].lower() == "h",
    )


def _tables(text: str) -> tuple[TableData, ...]:
    """The structured tables a real engine emits instead of leaking `<table>` markup."""
    if "<table" not in text.lower():
        return ()
    tables: list[TableData] = []
    for body in _TABLE_RE.findall(text):
        rows = [
            TableRow(cells=tuple(_table_cell(cell) for cell in _CELL_RE.finditer(row)))
            for row in _ROW_RE.findall(body)
        ]
        tables.append(TableData(rows=tuple(row for row in rows if row.cells)))
    return tuple(tables) or (TableData(),)


def _unit(vec: list[float]) -> tuple[float, ...]:
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return tuple(v / norm for v in vec)


def _merge_attrs(base: Mapping[str, str], changes: Mapping[str, str]) -> dict[str, str]:
    """Merge tags the way `Store.update_document_meta` promises: empty deletes, rest set."""
    merged = dict(base)
    for key, value in changes.items():
        if value:
            merged[key] = value
        else:
            merged.pop(key, None)
    return merged


class FakeOcr:
    """Splits raw utf-8 bytes into pages on \\f and into blocks on newlines.

    A line starting with `# ` becomes a `title` block and `<table>` markup becomes a
    `table` block: the fake declares `layout=True`, so it has to carry the structure the
    conformance suite checks for.
    """

    name = "fake"
    protocol_version = "ocr@2"
    settings_model: type[BaseModel] = FakeSettings
    capabilities = Capabilities(
        languages=("ru", "en"),
        bbox=True,
        tables=True,
        layout=True,
    )

    def __init__(self) -> None:
        self.closed = False

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True

    async def to_document(self, raw: RawDoc) -> Document:
        pages: list[Page] = []
        for page_index, page_text in enumerate(raw.data.decode("utf-8").split(PAGE_BREAK)):
            blocks: list[Block] = []
            for line_index, line in enumerate(page_text.splitlines()):
                if not line.strip():
                    continue
                text = line.strip()
                tables = _tables(text)
                block_type = "table" if tables else ("title" if text.startswith("# ") else "text")
                if block_type == "title":
                    text = text.removeprefix("# ").strip()
                blocks.append(
                    Block(
                        id=f"p{page_index}-b{line_index}",
                        type=block_type,
                        text=text,
                        tables=tables,
                        bbox=BBox(
                            x0=0.0,
                            y0=float(line_index * 20),
                            x1=float(min(PAGE_W, len(line) * 10 + 20)),
                            y1=float(line_index * 20 + 18),
                        ),
                    )
                )
            pages.append(Page(index=page_index, width=PAGE_W, height=PAGE_H, blocks=tuple(blocks)))
        return Document(id="", source=raw.uri, content_hash=raw.content_hash, pages=tuple(pages))


class FakeChunker:
    """Word windows per page, deterministic ids."""

    name = "fake"
    protocol_version = "chunker@2"
    settings_model: type[BaseModel] = FakeSettings
    capabilities = Capabilities(layout=True)

    def __init__(self) -> None:
        self.closed = False

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True

    async def chunk(self, doc: Document, opts: ChunkOptions) -> list[Chunk]:
        chunks: list[Chunk] = []
        step = max(1, opts.max_tokens - opts.overlap)
        for page in doc.pages:
            words = page.text.split()
            page_block_ids = tuple(b.id for b in page.blocks) or (f"p{page.index}-b0",)
            for start in range(0, len(words), step):
                window = words[start : start + opts.max_tokens]
                if len(window) < opts.min_tokens and chunks:
                    continue
                if not window:
                    continue
                chunks.append(
                    Chunk(
                        id=f"{doc.id}:{len(chunks)}",
                        document_id=doc.id,
                        text=" ".join(window),
                        order=len(chunks),
                        page_from=page.index,
                        page_to=page.index,
                        block_ids=page_block_ids,
                    )
                )
        return chunks


class FakeContextualizer:
    """Prefixes every chunk with its document source. Deterministic, no I/O."""

    name = "fake"
    protocol_version = "contextualizer@2"
    settings_model: type[BaseModel] = FakeSettings
    capabilities = Capabilities(languages=("ru", "en"), extra={"prefix": "source"})

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        return None

    async def aclose(self) -> None:
        return None

    async def contextualize(self, doc: Document, chunks: Sequence[Chunk]) -> list[Chunk]:
        prefix = f"[{doc.source}] "
        return [chunk.model_copy(update={"text": prefix + chunk.text}) for chunk in chunks]


class FakeEmbedder:
    """Hash-derived unit vectors. Records the kind it was asked for, ignores it in the math."""

    name = "fake"
    protocol_version = "embedder@2"
    settings_model: type[BaseModel] = FakeSettings
    capabilities = Capabilities(extra={"dim": "8", "context_window": "128000"})

    def __init__(self, dim: int = 8) -> None:
        self.dim = dim
        self.closed = False
        self.last_kind: EmbedKind | None = None
        self.kinds: list[EmbedKind] = []

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True

    async def embed(
        self,
        texts: Sequence[str],
        opts: EmbedOptions,
        *,
        kind: EmbedKind = "document",
    ) -> list[Embedding]:
        self.last_kind = kind
        self.kinds.append(kind)
        vectors: list[Embedding] = []
        for text in texts:
            digest = _sha(text).encode("ascii")
            raw = [digest[i % len(digest)] / 255.0 - 0.5 for i in range(self.dim)]
            vectors.append(_unit(raw))
        return vectors


def _filter_attrs_match(stored: Mapping[str, str], wanted: Mapping[str, str]) -> bool:
    """Exact match, except reserved `owner` also matches `*` (ADR-0075; cf. pgvector `where`)."""
    for key, value in wanted.items():
        if stored.get(key) != value and (key != "owner" or stored.get("owner") != "*"):
            return False
    return True


class FakeStore:
    """Brute-force cosine store in a dict."""

    name = "fake"
    protocol_version = "store@10"
    settings_model: type[BaseModel] = FakeSettings
    capabilities = Capabilities(incremental=True)

    def __init__(self, dim: int = 8, clock: Callable[[], datetime] | None = None) -> None:
        self.dim = dim
        self.closed = False
        # A seam, not a setting: a test that orders by `added_at` must not wait for the wall.
        self.clock: Callable[[], datetime] = clock or (lambda: datetime.now(UTC))
        self._items: dict[tuple[str, str], ChunkVec] = {}
        self._sources: dict[tuple[str, str], str] = {}
        self._documents: dict[tuple[str, str], Document] = {}
        self._added: dict[tuple[str, str], datetime] = {}

    def _arrive(self, ns: str, document_id: str) -> None:
        """The first write names the arrival; a later one is the same document (store@10)."""
        if (ns, document_id) not in self._added:
            self._added[(ns, document_id)] = self.clock()

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True

    async def upsert(self, ns: str, items: Sequence[ChunkVec]) -> None:
        for item in items:
            if len(item.embedding) != self.dim:
                raise ValueError(f"vector dim {len(item.embedding)} != store dim {self.dim}")
            self._items[(ns, item.chunk.id)] = item
            self._arrive(ns, item.chunk.document_id)

    async def query(
        self,
        ns: str,
        vec: Embedding,
        k: int,
        flt: StoreFilter | None = None,
    ) -> list[Hit]:
        if k <= 0:
            return []
        scored: list[Hit] = []
        for (item_ns, _), item in self._items.items():
            if item_ns != ns:
                continue
            if flt and flt.document_ids and item.chunk.document_id not in flt.document_ids:
                continue
            if flt and flt.attrs and not _filter_attrs_match(item.chunk.attrs, flt.attrs):
                continue
            score = sum(a * b for a, b in zip(vec, item.embedding, strict=True))
            scored.append(Hit(chunk=item.chunk, score=score, score_kind="cosine"))
        scored.sort(key=lambda h: (-h.score, h.chunk.id))
        return scored[:k]

    async def replace_document(
        self,
        ns: str,
        document_id: str,
        items: Sequence[ChunkVec],
        *,
        source: str = "",
        document: Document | None = None,
    ) -> None:
        """Atomic swap: build the new mapping, then rebind. Never leaves a gap."""
        staged = {
            key: item
            for key, item in self._items.items()
            if not (key[0] == ns and item.chunk.document_id == document_id)
        }
        for item in items:
            if len(item.embedding) != self.dim:
                raise ValueError(f"vector dim {len(item.embedding)} != store dim {self.dim}")
            if item.chunk.document_id != document_id:
                raise ValueError("chunk belongs to another document")
            staged[(ns, item.chunk.id)] = item
        self._items = staged
        if items:
            self._sources[(ns, document_id)] = source
            self._arrive(ns, document_id)
        else:
            self._sources.pop((ns, document_id), None)
            self._added.pop((ns, document_id), None)
        if items and document is not None:
            if document.id != document_id:
                raise ValueError("document belongs to another id")
            self._documents[(ns, document_id)] = document
        else:
            self._documents.pop((ns, document_id), None)

    async def document(
        self,
        ns: str,
        document_id: str,
        *,
        page_from: int | None = None,
        page_to: int | None = None,
    ) -> Document | None:
        document = self._documents.get((ns, document_id))
        if document is None or (page_from is None and page_to is None):
            return document
        pages = tuple(
            page
            for page in document.pages
            if (page_from is None or page.index >= page_from)
            and (page_to is None or page.index <= page_to)
        )
        return document.model_copy(update={"pages": pages})

    async def delete_document(self, ns: str, document_id: str) -> int:
        keys = [
            key
            for key, item in self._items.items()
            if key[0] == ns and item.chunk.document_id == document_id
        ]
        for key in keys:
            del self._items[key]
        self._sources.pop((ns, document_id), None)
        self._documents.pop((ns, document_id), None)
        self._added.pop((ns, document_id), None)
        return len(keys)

    async def document_by_hash(self, ns: str, content_hash: str) -> DocumentStat | None:
        if not content_hash:
            return None
        for (item_ns, document_id), document in self._documents.items():
            if item_ns == ns and document.content_hash == content_hash:
                return next(
                    (
                        stat
                        for stat in await self.document_stats(ns)
                        if stat.document_id == document_id
                    ),
                    None,
                )
        return None

    async def update_document_meta(
        self,
        ns: str,
        document_id: str,
        *,
        title: str | None = None,
        attrs: Mapping[str, str] | None = None,
    ) -> DocumentStat | None:
        document = self._documents.get((ns, document_id))
        if document is None:
            # A chunk-only document has no canonical row to name (store@7, ADR-0036).
            return None
        if title is not None:
            document = document.model_copy(
                update={"title": title, "title_source": "uploader" if title else ""}
            )
        if attrs is not None:
            document = document.model_copy(update={"attrs": _merge_attrs(document.attrs, attrs)})
            for key, item in list(self._items.items()):
                if key[0] != ns or item.chunk.document_id != document_id:
                    continue
                chunk = item.chunk.model_copy(
                    update={"attrs": _merge_attrs(item.chunk.attrs, attrs)}
                )
                self._items[key] = item.model_copy(update={"chunk": chunk})
        if title is not None or attrs is not None:
            self._documents[(ns, document_id)] = document
        return next(
            (stat for stat in await self.document_stats(ns) if stat.document_id == document_id),
            None,
        )

    async def count(self, ns: str) -> int:
        return sum(1 for item_ns, _ in self._items if item_ns == ns)

    async def document_stats(self, ns: str) -> tuple[DocumentStat, ...]:
        grouped: dict[str, list[Chunk]] = {}
        for (item_ns, _), item in self._items.items():
            if item_ns != ns:
                continue
            grouped.setdefault(item.chunk.document_id, []).append(item.chunk)
        return tuple(
            self._stat(ns, document_id, chunks) for document_id, chunks in sorted(grouped.items())
        )

    def _stat(self, ns: str, document_id: str, chunks: Sequence[Chunk]) -> DocumentStat:
        """One listing row: the chunk aggregate, and the canonical metadata when it is kept."""
        key = (ns, document_id)
        stat = DocumentStat(
            document_id=document_id,
            chunks=len(chunks),
            page_from=min(chunk.page_from for chunk in chunks),
            page_to=max(chunk.page_to for chunk in chunks),
            source=self._sources.get(key, ""),
            added_at=self._added.get(key),
        )
        document = self._documents.get(key)
        if document is None:
            return stat
        return stat.model_copy(
            update={
                "page_from": 0,
                "page_to": len(document.pages) - 1,
                "page_count": len(document.pages),
                "source_name": document.source_name,
                "content_hash": document.content_hash,
                "title": document.title,
                "title_source": document.title_source,
                "heading": document.heading,
                "origin": document.origin,
                "attrs": dict(document.attrs),
            }
        )

    async def document_stat(self, ns: str, document_id: str) -> DocumentStat | None:
        return next(
            (s for s in await self.document_stats(ns) if s.document_id == document_id),
            None,
        )

    async def documents_by_source(self, ns: str, source: str) -> tuple[DocumentStat, ...]:
        return tuple(s for s in await self.document_stats(ns) if s.source == source)

    async def chunks(
        self,
        ns: str,
        document_id: str,
        *,
        page_from: int | None = None,
        page_to: int | None = None,
    ) -> DocumentChunks:
        selected = [
            item.chunk
            for (item_ns, _), item in self._items.items()
            if item_ns == ns and item.chunk.document_id == document_id
        ]
        if page_from is not None:
            selected = [chunk for chunk in selected if chunk.page_to >= page_from]
        if page_to is not None:
            selected = [chunk for chunk in selected if chunk.page_from <= page_to]
        selected.sort(key=lambda chunk: (chunk.order, chunk.id))
        return DocumentChunks(
            document_id=document_id,
            source=self._sources.get((ns, document_id), ""),
            chunks=tuple(selected),
        )

    async def search_lexical(
        self,
        ns: str,
        query: str,
        k: int,
        flt: StoreFilter | None = None,
    ) -> list[Hit]:
        """Toy lexical stand-in: token overlap normalised by chunk length."""
        if k <= 0:
            return []
        query_tokens = set(_tokens(query))
        if not query_tokens:
            return []
        scored: list[Hit] = []
        for (item_ns, _), item in self._items.items():
            if item_ns != ns:
                continue
            if flt and flt.document_ids and item.chunk.document_id not in flt.document_ids:
                continue
            if flt and flt.attrs and not _filter_attrs_match(item.chunk.attrs, flt.attrs):
                continue
            chunk_tokens = _tokens(item.chunk.text)
            overlap = len(query_tokens & set(chunk_tokens))
            if not overlap:
                continue
            score = overlap / math.sqrt(len(chunk_tokens) or 1)
            scored.append(Hit(chunk=item.chunk, score=score, score_kind="lexical"))
        scored.sort(key=lambda h: (-h.score, h.chunk.id))
        return scored[:k]

    async def count_lexical(self, ns: str) -> int:
        return await self.count(ns)


class FakeAnswerer:
    """Echoes the best hit and cites every hit it was shown. Never calls a model."""

    name = "fake"
    protocol_version = "answerer@2"
    settings_model: type[BaseModel] = FakeSettings
    capabilities = Capabilities(extra={"context_window": "128000"})

    def __init__(self, context_window: int = 128_000) -> None:
        self.closed = False
        self.capabilities = Capabilities(extra={"context_window": str(context_window)})

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        best = hits[0].chunk.text if hits else ""
        citations = tuple(
            Citation(
                document_id=hit.chunk.document_id,
                chunk_id=hit.chunk.id,
                page_from=hit.chunk.page_from,
                page_to=hit.chunk.page_to,
                snippet=hit.chunk.text,
                snippet_plain=plain_text(hit.chunk.text),
                source=hit.source,
                block_ids=hit.chunk.block_ids,
            )
            for hit in hits[: opts.max_citations]
        )
        return Answer(text=f"[{opts.prompt}] {query} -> {best}", citations=citations)


class FakeAgentAnswerer:
    """Agentic stand-in: runs two extra searches through the injected facade.

    Proves the core needs no `if agentic:` branch: the loop lives here, the facade is
    `deps["search"]`, the budget comes from AnswerOptions.
    """

    name = "fake-agent"
    protocol_version = "answerer@2"
    settings_model: type[BaseModel] = FakeSettings
    capabilities = Capabilities(extra={"context_window": "128000", "agentic": "true"})

    def __init__(self) -> None:
        self.closed = False
        self.searches: list[str] = []
        self._search = None

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self._search = deps.search
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        if self._search is None:
            raise RuntimeError("agentic answerer requires deps['search']")
        found = list(hits)
        for sub_query in (f"{query} оплата", f"{query} штраф"):
            self.searches.append(sub_query)
            found.extend(await self._search(sub_query, 2))
        best = found[0].chunk.text if found else ""
        return Answer(text=f"agent[{len(self.searches)} searches]: {best}")


class FakeRetriever:
    """Delegates to the store from deps; exists to exercise the optional stage."""

    name = "fake"
    protocol_version = "retriever@2"
    settings_model: type[BaseModel] = FakeSettings
    capabilities = Capabilities(extra={"mode": "hybrid"})

    def __init__(self) -> None:
        self.closed = False
        self._store: Store | None = None

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self._store = deps.store
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True

    async def retrieve(self, req: RetrievalRequest) -> list[Hit]:
        if self._store is None:
            raise RuntimeError("retriever needs a store in deps")
        return await self._store.query(req.ns, req.embedding, req.k, req.filter)


class FakeReranker:
    """Longest chunk first: stable and obviously different from score order."""

    name = "fake"
    protocol_version = "reranker@2"
    settings_model: type[BaseModel] = FakeSettings
    capabilities = Capabilities()

    def __init__(self) -> None:
        self.closed = False

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True

    async def rerank(self, query: str, hits: Sequence[Hit], opts: RerankOptions) -> list[Hit]:
        ordered = sorted(hits, key=lambda h: (-len(h.chunk.text), h.chunk.id))[: opts.top_n]
        return [hit.model_copy(update={"score_kind": "rerank"}) for hit in ordered]


class FakeConnector:
    """Serves in-memory documents by uri."""

    name = "fake"
    protocol_version = "connector@2"
    settings_model: type[BaseModel] = FakeSettings
    capabilities = Capabilities()

    def __init__(self, docs: Mapping[str, bytes] | None = None) -> None:
        self.closed = False
        self._docs: dict[str, bytes] = dict(docs or {})

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True

    def describe(self) -> ConnectorInfo:
        return ConnectorInfo(name=self.name)

    async def discover(self) -> AsyncIterator[SourceRef]:
        for uri in sorted(self._docs):
            yield SourceRef(uri=uri)

    async def fetch(self, ref: SourceRef) -> RawDoc:
        try:
            data = self._docs[ref.uri]
        except KeyError as exc:
            raise FileNotFoundError(ref.uri) from exc
        return RawDoc(uri=ref.uri, data=data, media_type="text/plain")


class RecordingTracer:
    """Test tracer: records span names in order."""

    def __init__(self) -> None:
        self.names: list[str] = []
        self.attrs: list[dict[str, str]] = []

    @contextmanager
    def span(self, name: str, attrs: Mapping[str, Any]) -> Generator[None, None, None]:
        self.names.append(name)
        self.attrs.append({str(k): str(v) for k, v in attrs.items()})
        yield


__all__ = [
    "FakeAgentAnswerer",
    "FakeAnswerer",
    "FakeChunker",
    "FakeConnector",
    "FakeContextualizer",
    "FakeEmbedder",
    "FakeOcr",
    "FakeReranker",
    "FakeRetriever",
    "FakeSettings",
    "FakeStore",
    "RecordingTracer",
]
