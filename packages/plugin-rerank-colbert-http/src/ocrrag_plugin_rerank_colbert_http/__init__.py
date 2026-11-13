"""Reranker plugin over an HTTP ColBERT service. No torch in the pipeline process."""

from .reranker import ColbertHttpReranker
from .settings import ColbertHttpRerankSettings

__all__ = ["ColbertHttpRerankSettings", "ColbertHttpReranker"]
