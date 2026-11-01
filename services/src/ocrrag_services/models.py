"""Shared shape of data crossing the use-case boundary."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class ServiceModel(BaseModel):
    """Frozen, closed data crossing the use-case boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class SourceBytes(ServiceModel):
    """The original bytes of an indexed document, with the type their signature proves.

    `content_hash` is the address the bytes were stored under; an adapter turns it into
    an `ETag`, and the client may cache the response forever (ADR-0034).
    """

    document_id: str
    data: bytes
    media_type: str
    content_hash: str = ""


class PageImage(ServiceModel):
    """One rasterised page, ready to be drawn under the OCR text.

    The media type is fixed: the service re-encodes to WebP once and the cache stores that
    exact form, so a caller never has to negotiate or convert.
    """

    document_id: str
    index: int
    data: bytes
    max_side: int
    content_hash: str = ""
    media_type: str = "image/webp"


__all__ = ["PageImage", "ServiceModel", "SourceBytes"]
