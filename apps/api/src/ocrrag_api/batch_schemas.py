"""Request bodies for bounded document batch operations."""

from dataclasses import dataclass
from typing import Literal

from litestar.datastructures import UploadFile
from ocrrag_services import MAX_FILTER_DOCUMENTS
from pydantic import Field

from .schemas import ApiModel


@dataclass(frozen=True, slots=True)
class BatchUploadForm:
    """Files and a JSON array of their titles in the same order."""

    files: list[UploadFile]
    titles: str


class BatchRequest(ApiModel):
    """Best-effort metadata changes or deletion for a bounded set of documents.

    `adopt_heading` names each document by the heading the OCR read in it (ADR-0091). The
    server reads the heading itself; a document a person already named is a failed item.
    """

    action: Literal["tag", "untag", "delete", "adopt_heading"]
    document_ids: tuple[str, ...] = Field(min_length=1, max_length=MAX_FILTER_DOCUMENTS)
    attrs: dict[str, str] = Field(default_factory=dict)
