"""The corpus as an app reads it: a page of documents, a name, a named set.

Three reads that answer one question - «what is in my corpus» - and change together: a page
of it, the name of one row, and the exact set a search list already knows. They sat in the
service facade, which then had one method per use case; a facade that restates every use
case's keyword arguments is a second signature to keep in step, not a seam.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from .policy import (
    DEFAULT_PAGE_SIZE,
    MAX_FILTER_DOCUMENTS,
    OWNER_ATTR,
    CorpusSort,
    can_see,
    tenant_scope_owner,
)
from .principal import Principal
from .use_cases import documents as document_use_cases
from .use_cases.checks import _check_range
from .views import DocumentInfo, DocumentPage

if TYPE_CHECKING:
    from .service import PipelineService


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
    """One page of the corpus: the filters and the cursor are the caller's, the set is ours."""
    return await document_use_cases.document_page(
        service,
        principal,
        limit=limit,
        after=after,
        q=q,
        sort=sort,
        origins=origins,
        attrs=attrs,
    )


async def document_label(service: PipelineService, principal: Principal, document_id: str) -> str:
    """How a person names one document, for a job card that must not ask twice."""
    return await document_use_cases.document_label(service, principal, document_id)


async def document_rows(
    service: PipelineService, principal: Principal, ids: Sequence[str]
) -> tuple[DocumentInfo, ...]:
    """Exactly the documents named, in the order named, on one read.

    A list that knows which documents it is about - ten search rows, a page of citations -
    used to ask once per id for a name and a page count: ten requests for two values, and a
    shape that invites a client to loop. The ids are a filter, not a paging problem.

    An id the corpus no longer holds is simply absent from the result: the caller already
    knows which ids it asked for, and a placeholder row would be a document the index does
    not have. The scope is the corpus read (`search`), the same one the list needs.
    """
    principal.require("search")
    wanted = tuple(dict.fromkeys(ids))
    if not wanted:
        return ()
    _check_range("document_ids", len(wanted), 1, MAX_FILTER_DOCUMENTS)
    tenant_scope_owner(principal)
    stats = {
        stat.document_id: stat
        for stat in await service._pipeline.document_stats()
        if can_see(principal, stat.attrs.get(OWNER_ATTR))
    }
    return tuple(
        DocumentInfo.from_stat(stats[document_id]) for document_id in wanted if document_id in stats
    )


__all__ = ["document_label", "document_page", "document_rows"]
