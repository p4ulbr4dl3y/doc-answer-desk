"""Document use cases: the corpus list, metadata, deletion and scanning.

They answer "what does the index hold and what may be changed about it", which is a
different reason to change from reading a page or ingesting bytes.
"""

from __future__ import annotations

import hashlib
import logging
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import anyio
from ocrrag_core import (
    ConfigError,
    DocumentStat,
    OcrRagError,
    PermanentError,
    SourceRef,
    heading_offer,
    normalize_title,
)
from ocrrag_lib_storage import UPLOAD_URI_PREFIX, sniff_media_type

from ..naming import corpus_name
from ..policy import (
    DEFAULT_PAGE_SIZE,
    MAX_CORPUS_QUERY_CHARS,
    MAX_DOCUMENT_ATTR_CHARS,
    MAX_DOCUMENT_ATTRS,
    MAX_DOCUMENT_ORIGINS,
    MAX_PAGE_SIZE,
    ORIGIN_TOKENS,
    OWNER_ATTR,
    CorpusSort,
    can_see,
    is_provenance_attr,
    tenant_scope_owner,
)
from ..principal import Principal
from ..views import (
    AttrFacet,
    DeleteReport,
    DocumentFacets,
    DocumentInfo,
    DocumentNotFound,
    DocumentPage,
    OriginFacet,
    ScanReport,
    SourceChange,
    SourceGone,
)
from .checks import _check_document_attrs, _check_owner_write, _check_range, _require_owner_or_admin
from .corpus_rank import relevance_key
from .ingest import _indexed_by_source

if TYPE_CHECKING:
    from ..service import PipelineService


log = logging.getLogger(__name__)


async def delete_document(
    service: PipelineService, principal: Principal, document_id: str
) -> DeleteReport:
    """Remove a document from search, the canonical store and the local caches.

    A hard delete, not a tombstone: the index is the only copy of the OCR result, and
    keeping a hidden row would keep its text in every backup. The stored bytes and the
    rendered pages go with it, because a scan left on disk is the same document after
    the index forgot it. The layout audit keeps a `forget` line and the session journal
    keeps its snippets: both are append-only history, not a second copy of the corpus
    (ADR-0062). Citations already written to a session keep their stored snippet, so an
    old answer still shows what it cited; the reader for this id becomes empty
    (ADR-0033).
    """
    principal.require("ingest")
    if not document_id:
        raise ConfigError("document_id is empty")
    tenant_scope_owner(principal)
    document = await service._pipeline.document(document_id)
    if document is None or not can_see(principal, document.attrs.get(OWNER_ATTR)):
        raise DocumentNotFound(f"document {document_id!r} not found")
    _require_owner_or_admin(principal, document.attrs.get(OWNER_ATTR))
    chunks = await service._pipeline.delete_document(document_id)
    # An id is a content hash, so the same bytes come back as the same document. Its
    # corrections must not: they belong to the document that was deleted.
    await anyio.to_thread.run_sync(service._layouts.forget, document_id)
    await _forget_artifacts(service, document.content_hash, document_id)
    return DeleteReport(namespace=service.namespace, document_id=document_id, chunks=chunks)


async def _forget_artifacts(service: PipelineService, content_hash: str, document_id: str) -> None:
    """Drop the bytes and rendered pages of a deleted document.

    The store row is already gone, so cleanup is best effort: a missing blob or page is
    already the desired state, and an I/O failure is logged rather than reported as a
    failed delete the client would retry into a 404. The OCR cache is not reachable
    from this layer without a new port, so it is cleaned by the separate task named in
    ADR-0062.
    """
    if not content_hash:
        return
    for name, forget in (
        ("blob", service._blobs.delete),
        ("page cache", service._pages.delete_document),
    ):
        try:
            await forget(content_hash)
        except (OcrRagError, OSError) as exc:
            log.warning(
                "document %s: %s cleanup failed: %s",
                document_id,
                name,
                exc,
                extra={"document_id": document_id, "artifact": name},
            )


async def update_document_meta(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    *,
    title: str | None = None,
    attrs: Mapping[str, str] | None = None,
) -> DocumentInfo:
    """Rename a document and set or remove its tags, without a re-ingest.

    `ingest` is the write scope: metadata is part of the indexed corpus, so a token
    that may only search must not rename what other callers cite (ADR-0036). An empty
    title is refused rather than silently reverted to the OCR heading: a cleared name
    would otherwise look like a successful save.
    """
    principal.require("ingest")
    if not document_id:
        raise ConfigError("document_id is empty")
    if title is not None:
        clean = normalize_title(title)
        if not clean:
            raise ConfigError("title must be a visible line of text")
        title = clean
    if attrs is not None:
        _check_document_attrs(attrs)
        _check_owner_write(principal, attrs)
    tenant_scope_owner(principal)
    probe = await service._pipeline.document_stat(document_id)
    if probe is None or not can_see(principal, probe.attrs.get(OWNER_ATTR)):
        raise DocumentNotFound(f"document {document_id!r} not found")
    _require_owner_or_admin(principal, probe.attrs.get(OWNER_ATTR))
    stat = await service._pipeline.update_document_meta(document_id, title=title, attrs=attrs)
    if stat is None:
        raise DocumentNotFound(f"document {document_id!r} not found")
    return DocumentInfo.from_stat(stat)


async def scan_sources(service: PipelineService, principal: Principal) -> ScanReport:
    """Compare what the connector offers with what the index holds; change nothing.

    A source is `unchanged` when its bytes are already indexed, `changed` when the uri
    is indexed with other bytes, and `added` when neither holds. `missing` is a
    connector document whose uri discovery no longer offers, excluding an id that also
    appears above: a renamed file is one document, not a deletion (ADR-0033).

    `changed` looks at every document with that uri, not only connector ones: the list
    of a legacy index predates `origin`, and "this address is indexed" is a fact about
    the address. Only `missing` is scoped to `origin = "connector"`, because that is
    the group a client offers to delete.
    """
    principal.require("ingest")
    refs = await service._pipeline.sources()
    tenant_scope_owner(principal)
    indexed = _indexed_by_source(
        tuple(
            stat
            for stat in await service._pipeline.document_stats()
            if can_see(principal, stat.attrs.get(OWNER_ATTR))
        )
    )
    discovered = {ref.uri for ref in refs}
    added: list[SourceChange] = []
    changed: list[SourceChange] = []
    unchanged: list[SourceChange] = []
    for ref in refs:
        by_hash = await service._pipeline.document_by_hash(await service._pipeline.source_hash(ref))
        if by_hash is not None and not can_see(principal, by_hash.attrs.get(OWNER_ATTR)):
            by_hash = None
        if by_hash is not None:
            unchanged.append(
                SourceChange(uri=ref.uri, state="unchanged", document_id=by_hash.document_id)
            )
            continue
        stale = indexed.get(ref.uri)
        if stale is None:
            added.append(SourceChange(uri=ref.uri, state="added"))
        else:
            changed.append(
                SourceChange(uri=ref.uri, state="changed", document_id=stale.document_id)
            )
    live_ids = {change.document_id for change in (*changed, *unchanged) if change.document_id}
    missing = tuple(
        SourceChange(uri=stat.source, state="missing", document_id=stat.document_id)
        for stat in sorted(indexed.values(), key=lambda item: item.source)
        if stat.origin == "connector"
        and stat.source not in discovered
        and stat.document_id not in live_ids
    )
    return ScanReport(
        namespace=service.namespace,
        added=tuple(added),
        changed=tuple(changed),
        unchanged=tuple(unchanged),
        missing=missing,
        scanned_at=datetime.now(UTC),
    )


def check_attr_pair(key: str, value: str) -> tuple[str, str]:
    """A tag filter must name a tag a reader can see and type: bounded, not provenance.

    Provenance keys are refused rather than ignored, because a filter that matches nothing
    looks exactly like a corpus without those documents, while the facets deliberately omit
    the keys - so the reader could never explain the empty answer (ADR-0065).
    """
    key = key.strip()
    value = value.strip()
    if not key or not value:
        # A tag is a label a reader typed: `update_document_meta` removes an empty value,
        # so a filter for one could only ever match nothing.
        raise ConfigError("a tag key and value must not be blank")
    if is_provenance_attr(key):
        raise ConfigError(f"{key!r} is provenance, not a reader tag")
    if len(key) > MAX_DOCUMENT_ATTR_CHARS or len(value) > MAX_DOCUMENT_ATTR_CHARS:
        raise ConfigError(
            f"a tag key and value must be at most {MAX_DOCUMENT_ATTR_CHARS} characters"
        )
    return key, value


def parse_attr_pair(raw: str) -> tuple[str, str]:
    """One `key=value` filter, parsed once for every adapter (ADR-0065).

    Split on the first `=`: a value may contain one, a key may not.
    """
    key, sep, value = raw.strip().partition("=")
    if not sep:
        raise ConfigError(f"attrs must be key=value, got {raw!r}")
    return check_attr_pair(key, value)


def origin_bucket(origin: str) -> str:
    """The filter token a stored origin belongs to: unknown covers empty and future ones."""
    return origin if origin in ORIGIN_TOKENS else "unknown"


def matches_corpus_filters(
    stat: DocumentStat, origins: Sequence[str], attrs: Sequence[tuple[str, str]]
) -> bool:
    """Several origins mean "any of", several tags mean "all of", and the two axes are "and".

    Exactly the semantics the chips had on the client (`matchesFilters`), so moving the
    filter to the server did not change what a click on a chip does.
    """
    if origins and origin_bucket(stat.origin) not in origins:
        return False
    return all(stat.attrs.get(key) == value for key, value in attrs)


def corpus_facets(stats: Iterable[DocumentStat]) -> DocumentFacets:
    """What this set is made of, counted over all of it and not over one page."""
    origins: Counter[str] = Counter()
    attrs: Counter[tuple[str, str]] = Counter()
    for stat in stats:
        origins[origin_bucket(stat.origin)] += 1
        for key, value in stat.attrs.items():
            if not is_provenance_attr(key):
                attrs[(key, value)] += 1
    return DocumentFacets(
        origins=tuple(
            OriginFacet(origin=token, count=origins[token])
            for token in ORIGIN_TOKENS
            if origins[token] > 0
        ),
        # Most used first, then by key and value: the same order the chips had when the
        # client counted them, so the bar does not reshuffle when the filter moves over.
        attrs=tuple(
            AttrFacet(key=key, value=value, count=count)
            for (key, value), count in sorted(
                attrs.items(), key=lambda item: (-item[1], item[0][0], item[0][1])
            )
        ),
    )


def _check_corpus_filters(origins: Sequence[str], attrs: Sequence[tuple[str, str]]) -> None:
    if len(origins) > MAX_DOCUMENT_ORIGINS:
        raise ConfigError(f"at most {MAX_DOCUMENT_ORIGINS} origins per filter")
    for token in origins:
        if token not in ORIGIN_TOKENS:
            raise ConfigError(f"unknown origin {token!r}")
    if len(attrs) > MAX_DOCUMENT_ATTRS:
        raise ConfigError(f"at most {MAX_DOCUMENT_ATTRS} tags per filter")
    # The HTTP adapter parses `key=value` with `parse_attr_pair`; a Python caller reaches
    # this function directly, so the same rule holds twice rather than once per adapter.
    for key, value in attrs:
        check_attr_pair(key, value)


def _newest_first(stat: DocumentStat) -> tuple[float, str, str]:
    """Newest arrival first; documents that arrived together read by name (ADR-0095).

    A batch lands in one second and a migrated corpus in one instant, so the name is not a
    tie-break for a rare case: it is the order inside every group. A row without an arrival
    is older than any dated one - the list must not open with what it knows least about.
    """
    arrived = stat.added_at.timestamp() if stat.added_at is not None else float("-inf")
    return (-arrived, corpus_name(stat).casefold(), stat.document_id)


async def document_page(
    service: PipelineService,
    principal: Principal,
    *,
    limit: int = DEFAULT_PAGE_SIZE,
    after: str | None = None,
    q: str | None = None,
    sort: CorpusSort = "id",
    origins: Sequence[str] = (),
    attrs: Sequence[tuple[str, str]] = (),
) -> DocumentPage:
    """Indexed documents, keyset-paginated: the source of values for `document_ids`.

    `search` is the read-corpus scope: listing ids and chunk counts reveals the
    corpus, just as ranked chunks do, so the two belong to one privilege. The cursor
    is a `document_id`, like the sessions page uses a `session_id`: a document
    ingested between two requests cannot shift an item across a page boundary.

    `sort="added"` is newest first by `DocumentStat.added_at`, which a re-read keeps.
    `q`, `origins`, `attrs` and `sort` are applied before the cursor, so `total`, the
    facets, the pages and the search describe one set. Filtering on the client over the
    first page silently hid the rest of a large corpus (ADR-0065): a document with the
    right tag on page two was unfindable while `total` kept counting the whole corpus.
    """
    principal.require("search")
    _check_range("limit", limit, 1, MAX_PAGE_SIZE)
    if q is not None and len(q) > MAX_CORPUS_QUERY_CHARS:
        raise ConfigError(f"q must be at most {MAX_CORPUS_QUERY_CHARS} characters")
    wanted_origins = tuple(dict.fromkeys(origins))
    wanted_attrs = tuple(dict.fromkeys(attrs))
    _check_corpus_filters(wanted_origins, wanted_attrs)
    tenant_scope_owner(principal)
    stats = [
        stat
        for stat in await service._pipeline.document_stats()
        if can_see(principal, stat.attrs.get(OWNER_ATTR))
    ]
    needle = (q or "").strip().casefold()
    if needle:
        stats = [
            stat
            for stat in stats
            if needle
            in " ".join((stat.title, stat.source_name, stat.source, stat.heading)).casefold()
        ]
    # Counted before the chips narrow the set: a selected chip must not erase the
    # alternatives the reader did not select.
    facets = corpus_facets(stats)
    if wanted_origins or wanted_attrs:
        stats = [
            stat for stat in stats if matches_corpus_filters(stat, wanted_origins, wanted_attrs)
        ]
    if sort == "title":
        stats.sort(key=lambda stat: (corpus_name(stat).casefold(), stat.document_id))
    elif sort == "pages":
        stats.sort(
            key=lambda stat: (
                -(stat.page_to - stat.page_from),
                corpus_name(stat).casefold(),
                stat.document_id,
            )
        )
    elif sort == "chunks":
        stats.sort(key=lambda stat: (-stat.chunks, corpus_name(stat).casefold(), stat.document_id))
    elif sort == "added":
        stats.sort(key=_newest_first)
    elif sort == "relevance":
        stats.sort(key=lambda stat: relevance_key(stat, q or ""))
    total = len(stats)
    total_pages = sum(
        stat.page_count or ((stat.page_to - stat.page_from + 1) if stat.chunks else 0)
        for stat in stats
    )
    if after is not None:
        position = next(
            (index for index, stat in enumerate(stats) if stat.document_id == after), None
        )
        if position is None:
            raise ConfigError(f"unknown document cursor {after!r}")
        stats = stats[position + 1 :]
    page = stats[:limit]
    return DocumentPage(
        namespace=service.namespace,
        documents=tuple(DocumentInfo.from_stat(stat) for stat in page),
        total=total,
        total_pages=total_pages,
        next_after=page[-1].document_id if len(stats) > len(page) else None,
        facets=facets,
    )


async def document_label(service: PipelineService, principal: Principal, document_id: str) -> str:
    """How a person names one document, for a job card that must not ask twice."""
    return corpus_name(await _document_stat(service, principal, document_id))


async def adopt_heading(
    service: PipelineService, principal: Principal, document_id: str
) -> DocumentInfo:
    """Name a document by the heading the OCR read in it, because a person asked to.

    The heading is read here, not sent by the client: a list fetched a minute ago may show
    a heading a re-read has since replaced. A document a person already named is refused
    rather than renamed — the offer the client showed is no longer true — and so is one
    with no usable heading (ADR-0091).
    """
    principal.require("ingest")
    stat = await _document_stat(service, principal, document_id)
    if stat.title_source == "uploader" and stat.title.strip():
        raise ConfigError("the document already has a name a person gave it")
    heading = heading_offer(stat.title, stat.title_source, stat.heading)
    if not heading:
        raise ConfigError("the document has no heading to take a name from")
    return await update_document_meta(service, principal, document_id, title=heading)


async def _document_stat(
    service: PipelineService, principal: Principal, document_id: str
) -> DocumentStat:
    stat = await service._pipeline.document_stat(document_id)
    if stat is None or not can_see(principal, stat.attrs.get(OWNER_ATTR)):
        raise DocumentNotFound(f"document {document_id!r} not found")
    return stat


async def _source_bytes(
    service: PipelineService, principal: Principal, document_id: str
) -> tuple[bytes, str, str]:
    """Bytes, sniffed media type and the hash they are addressed by.

    The blob store is checked first; only a connector document whose blob is missing
    is fetched again, and the bytes are stored so the next request is local. A hash
    that no longer matches the indexed one means the file changed under its citation:
    the stored text and the scan would disagree, so the scan is not offered.
    """
    stat = await _document_stat(service, principal, document_id)
    if stat.content_hash:
        try:
            data = await service._blobs.read(stat.content_hash)
        except PermanentError:
            data = None
        else:
            return (
                data,
                sniff_media_type(data, hint=stat.source_name or stat.source),
                stat.content_hash,
            )
    if stat.origin == "upload" or stat.source.startswith(UPLOAD_URI_PREFIX):
        raise SourceGone(f"the stored bytes of document {document_id!r} are gone")
    if not stat.source:
        raise SourceGone(f"document {document_id!r} has no source to read from")
    try:
        raw = await service._pipeline.fetch_raw(SourceRef(uri=stat.source))
    except (OcrRagError, OSError) as exc:
        raise SourceGone(f"cannot read the source of document {document_id!r}: {exc}") from exc
    digest = raw.content_hash or hashlib.sha256(raw.data).hexdigest()
    if stat.content_hash and digest != stat.content_hash:
        raise SourceGone(f"the source of document {document_id!r} changed after indexing")
    await service._blobs.put(raw.data)
    return (
        raw.data,
        sniff_media_type(raw.data, hint=stat.source_name or stat.source or raw.uri),
        digest,
    )
