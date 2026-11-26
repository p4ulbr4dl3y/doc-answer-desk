"""Ingest use cases: bytes or a connector uri in, one report out.

Staging, dedupe, superseding and the corpus walk share one reason to change: how a
document enters the index. They are module functions over a `PipelineService` so the
facade stays a facade and no use case reaches another through a method table.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

import anyio
from ocrrag_core import ConfigError, DocumentStat, IngestEvent, RawDoc, SourceRef
from ocrrag_lib_storage import UPLOAD_URI_PREFIX, safe_name, sniff_media_type

from ..documents import expand_paths, read_raw
from ..policy import OWNER_ATTR, can_see, stamp_owner_attrs, tenant_scope_owner
from ..principal import Principal
from ..views import DocumentNotFound, IngestReport, SourceInfo, SourcesView, StagedUpload
from .checks import _check_document_attrs, _check_ingest_items, _check_owner_write

if TYPE_CHECKING:
    from ..service import PipelineService


async def ingest_paths(
    service: PipelineService, principal: Principal, paths: Sequence[Path]
) -> tuple[IngestReport, ...]:
    """Ingest explicit files or directories; deterministic order, idempotent per document."""
    principal.require("ingest")
    _check_ingest_items("paths", paths)
    files = await anyio.to_thread.run_sync(expand_paths, tuple(paths))
    return tuple([await _ingest_file(service, principal, path) for path in files])


async def ingest_file(
    service: PipelineService,
    principal: Principal,
    path: Path,
    *,
    progress: Callable[[IngestEvent], None] | None = None,
) -> IngestReport:
    """Ingest one already-expanded file: what a job calls per item to report progress."""
    principal.require("ingest")
    return await _ingest_file(service, principal, path, progress=progress)


async def _ingest_file(
    service: PipelineService,
    principal: Principal,
    path: Path,
    *,
    progress: Callable[[IngestEvent], None] | None = None,
) -> IngestReport:
    raw = await read_raw(path)
    previous = await _previous_meta(
        service, principal, content_hash=raw.content_hash, source=str(path)
    )
    await _require_no_foreign(service, principal, content_hash=raw.content_hash, source=str(path))
    result = await service._pipeline.ingest_document(
        raw,
        title=_kept_title(previous),
        attrs=stamp_owner_attrs(principal, previous.attrs if previous is not None else None),
        origin="path",
        progress=progress,
        versions_for=service._layouts.versions,
    )
    return IngestReport.from_result(result)


async def stage_upload(
    service: PipelineService, principal: Principal, *, name: str, data: bytes
) -> StagedUpload:
    """Check the bytes, persist them once and return the id `ingest_upload` accepts.

    The media type comes from the signature, never from the name or the declared
    content type: a `.pdf` that is a ZIP is refused before a job exists. Staging is
    separate from ingest so the upload request stays short even when OCR takes minutes
    (ADR-0033).
    """
    principal.require("ingest")
    media_type = sniff_media_type(data, hint=name)
    upload_id = await service._blobs.put(data)
    return StagedUpload(
        upload_id=upload_id,
        name=safe_name(name),
        media_type=media_type,
        size=len(data),
    )


async def ingest_upload(
    service: PipelineService,
    principal: Principal,
    upload_id: str,
    *,
    title: str = "",
    name: str = "",
    attrs: Mapping[str, str] | None = None,
    public: bool = False,
    progress: Callable[[IngestEvent], None] | None = None,
) -> IngestReport:
    """OCR bytes that were staged earlier; identical bytes are indexed once.

    A repeated upload of the same content returns the existing document without a
    second OCR pass or embedding call. `name` is the original file name and `title` a
    name typed by the uploader; both are data, not inferences, and the first ingest
    wins because changing a display name is not a reason to re-run OCR (ADR-0033).
    """
    principal.require("ingest")
    if attrs is not None:
        _check_document_attrs(attrs)
        _check_owner_write(principal, attrs)
    tenant_scope_owner(principal)
    existing = await service._pipeline.document_by_hash(upload_id)
    if existing is not None and not can_see(principal, existing.attrs.get(OWNER_ATTR)):
        # Same bytes, another owner: re-ingesting would steal the document id.
        raise DocumentNotFound(f"document {upload_id!r} not found")
    if existing is not None:
        return IngestReport.from_stat(service.namespace, existing)
    data = await service._blobs.read(upload_id)
    raw = RawDoc(
        uri=f"{UPLOAD_URI_PREFIX}{upload_id}",
        data=data,
        # The bytes were checked at staging; sniffing again keeps a hand-made id honest
        # without trusting anything the caller wrote down earlier.
        media_type=sniff_media_type(data, hint=name),
        content_hash=upload_id,
    )
    owner_attrs = stamp_owner_attrs(
        principal,
        existing.attrs if existing is not None else None,
        public=public,
    )
    merged_attrs = {**attrs, **owner_attrs} if attrs is not None else owner_attrs
    result = await service._pipeline.ingest_document(
        raw,
        title=title,
        attrs=merged_attrs,
        source_name=safe_name(name) if name else "",
        origin="upload",
        progress=progress,
        versions_for=service._layouts.versions,
    )
    return IngestReport.from_result(result)


async def ingest_sources(
    service: PipelineService, principal: Principal, uris: Sequence[str]
) -> tuple[IngestReport, ...]:
    """Ingest named connector sources; `uri` is the value `SourceInfo` advertises."""
    principal.require("ingest")
    _check_ingest_items("sources", uris)
    return tuple([await ingest_source(service, principal, uri) for uri in uris])


async def sources(service: PipelineService, principal: Principal) -> SourcesView:
    """What the connector discovers, and which of it the index already holds.

    The join is by uri: "this address is indexed" is a fact a list can answer without
    reading a single file, which is why opening the ingest screen is cheap even when
    the connector is remote. `POST /sources/scan` answers the byte-level question and
    is the explicit, expensive action (ADR-0033).
    """
    principal.require("ingest")
    tenant_scope_owner(principal)
    refs = await service._pipeline.sources()
    indexed = _indexed_by_source(
        tuple(
            stat
            for stat in await service._pipeline.document_stats()
            if can_see(principal, stat.attrs.get("owner"))
        )
    )
    connector = service._pipeline.description().connector
    return SourcesView(
        sources=tuple(_source_info(ref, indexed.get(ref.uri)) for ref in refs),
        connector=connector.name,
        location=connector.location,
    )


async def ingest_source(
    service: PipelineService,
    principal: Principal,
    uri: str,
    *,
    title: str = "",
    progress: Callable[[IngestEvent], None] | None = None,
) -> IngestReport:
    """Ingest one discovered source; idempotent per document id.

    A uri is the connector's identity for a source: after a successful ingest, any
    other document the connector previously produced for this uri is stale and is
    removed, so a changed file never leaves two searchable versions (ADR-0033).

    `title` is a name a person typed before queueing the file, the same data an upload
    carries: it wins over the OCR heading and over a name kept from an earlier reading
    (ADR-0090). Empty means nobody named it, and the earlier name stays.
    """
    principal.require("ingest")
    previous = await _previous_meta(service, principal, source=uri)
    await _require_no_foreign(service, principal, source=uri)
    result = await service._pipeline.ingest_document(
        SourceRef(uri=uri),
        title=title or _kept_title(previous),
        attrs=stamp_owner_attrs(principal, previous.attrs if previous is not None else None),
        origin="connector",
        progress=progress,
        versions_for=service._layouts.versions,
    )
    report = IngestReport.from_result(result)
    await _retire_superseded(service, principal, uri, report.document_id)
    return report


async def ingest_corpus(service: PipelineService, principal: Principal) -> tuple[IngestReport, ...]:
    """Ingest everything the connector discovers.

    An empty corpus is a configuration mistake, not a no-op: the operator asked for an
    index and the pipeline has nothing to index.
    """
    principal.require("ingest")
    view = await sources(service, principal)
    if not view.sources:
        raise ConfigError("connector found no sources")
    return tuple([await ingest_source(service, principal, source.uri) for source in view.sources])


async def _retire_superseded(
    service: PipelineService, principal: Principal, uri: str, keep_document_id: str
) -> int:
    """Delete connector documents for `uri` that the ingest just replaced.

    A new OCR run can mint a new document id, leaving the old row searchable under the
    same uri. Deletion happens only after the new document is written, so a failed
    ingest never removes the previous version (ADR-0033). Only documents this
    caller governs retire: another owner's stale row is not ours to delete.
    """
    stats = await service._pipeline.documents_by_source(uri)
    stale = [
        stat.document_id
        for stat in stats
        if stat.origin == "connector"
        and stat.document_id != keep_document_id
        and can_see(principal, stat.attrs.get(OWNER_ATTR))
        and (principal.is_corpus_admin() or stat.attrs.get(OWNER_ATTR) == principal.subject)
    ]
    removed = 0
    for document_id in stale:
        removed += await service._pipeline.delete_document(document_id)
    return removed


async def _previous_meta(
    service: PipelineService,
    principal: Principal,
    *,
    content_hash: str = "",
    source: str = "",
) -> DocumentStat | None:
    """The document these bytes or this address already belong to, if any.

    A repeat ingest is a new reading of the same document, not a new document: a tag a
    person set and a name an uploader typed must survive it (ADR-0033, ADR-0036). The
    hash wins because it is the document id; the source is the fallback for a connector
    file that changed on disk and would otherwise mint a new id.

    Another owner's document is not a previous reading: its tags stay unread and its
    owner stays untouched, so a re-ingest can neither snoop nor steal (ADR-0075).
    """
    tenant_scope_owner(principal)
    if content_hash:
        found = await service._pipeline.document_by_hash(content_hash)
        if found is not None and can_see(principal, found.attrs.get(OWNER_ATTR)):
            return found
        if found is not None:
            return None
    if source:
        stats = await service._pipeline.documents_by_source(source)
        visible = [stat for stat in stats if can_see(principal, stat.attrs.get(OWNER_ATTR))]
        if visible:
            return visible[0]
    return None


async def _require_no_foreign(
    service: PipelineService,
    principal: Principal,
    *,
    content_hash: str = "",
    source: str = "",
) -> None:
    """Fail closed when the same bytes or address already belong to someone else.

    A re-ingest that silently kept the id would transfer the document to the writer
    (F-08): a stranger holding identical bytes must get a 404, not a takeover.
    """
    tenant_scope_owner(principal)
    if not principal.is_corpus_admin():
        if content_hash:
            found = await service._pipeline.document_by_hash(content_hash)
            if found is not None and not can_see(principal, found.attrs.get(OWNER_ATTR)):
                raise DocumentNotFound(f"document {found.document_id!r} not found")
        if source:
            for stat in await service._pipeline.documents_by_source(source):
                if not can_see(principal, stat.attrs.get(OWNER_ATTR)):
                    raise DocumentNotFound(f"document {stat.document_id!r} not found")


def _kept_title(previous: DocumentStat | None) -> str:
    """An uploader's name is data; an OCR heading may improve with the next reading."""
    if previous is not None and previous.title_source == "uploader":
        return previous.title
    return ""


def _source_info(ref: SourceRef, stat: DocumentStat | None) -> SourceInfo:
    """One list row: the address, its stored document, and the discovery size.

    A connector that reports no size yields `0`, never a guess from the uri or a file name.
    """
    if stat is None:
        return SourceInfo(uri=ref.uri, size=_size_of(ref))
    return SourceInfo(
        uri=ref.uri,
        document_id=stat.document_id,
        title=stat.title,
        pages=stat.page_to - stat.page_from + 1,
        chunks=stat.chunks,
        size=_size_of(ref),
    )


def _size_of(ref: SourceRef) -> int:
    """Discovery size in bytes; a value that is not a non-negative integer is unknown."""
    try:
        size = int(ref.attrs.get("size", ""))
    except (TypeError, ValueError):
        return 0
    return size if size >= 0 else 0


def _indexed_by_source(stats: Sequence[DocumentStat]) -> dict[str, DocumentStat]:
    """One document per source uri: the address the index answers for.

    A uri normally has one document; a supersede in flight may briefly have two, so the
    first the store returns wins and both the source list and the scan agree on it.
    Documents without a source (an upload is addressed by hash) are not connector entries
    and have no place in this map.
    """
    by_source: dict[str, DocumentStat] = {}
    for stat in stats:
        if stat.source:
            by_source.setdefault(stat.source, stat)
    return by_source
